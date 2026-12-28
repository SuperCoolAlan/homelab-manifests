#!/usr/bin/env python3
"""Generate the per-app health/usage dashboards (folders listed in STACKS).

Usage: port-forward vmsingle to :18429 and victoria-logs to :19428, then
    python3 generate.py            # write JSON, drop panels whose queries return nothing
    python3 generate.py --check    # only report empty queries
Hand-built dashboards elsewhere in this directory are not touched.
"""
import json, os, sys, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
VM = os.environ.get("VM_URL", "http://localhost:18429")
VL = os.environ.get("VL_URL", "http://localhost:19428")
PROM = {"type": "prometheus", "uid": "prometheus"}
LOGS = {"type": "victoriametrics-logs-datasource", "uid": "${DS_VICTORIALOGS}"}
TAG = "homelab-app"
ERR = "(i(error) OR i(fatal) OR i(panic) OR i(exception) OR i(traceback))"
# Kept when empty: these legitimately have no series until something goes wrong.
SPARSE = ("OOMKilled", "i(error)", "5xx", "gatus_results_endpoint_success{name", "outputs_queue_num_drops", "falcosecurity_scap_n_drops",
          "unpackerr_")  # unpackerr extraction series only exist once something has been extracted


# ---------------------------------------------------------------- live checks
def vm_has_data(expr):
    url = f"{VM}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    with urllib.request.urlopen(url, timeout=30) as r:
        res = json.load(r)["data"]["result"]
    return any(x["value"][1] != "NaN" for x in res)


def vl_has_data(expr):
    q = expr.split(" | ")[0].strip() + " | limit 1"
    data = urllib.parse.urlencode({"query": q, "start": "7d"}).encode()
    try:
        with urllib.request.urlopen(f"{VL}/select/logsql/query", data=data, timeout=20) as r:
            return bool(r.read().strip())
    except OSError:
        return True  # VL unreachable: keep the panel rather than guess


# ---------------------------------------------------------------- panel helpers
class Board:
    def __init__(self, uid, title, description):
        self.uid, self.title, self.description = uid, title, description
        self.panels, self.y, self.x, self.row_h, self.next_id = [], 0, 0, 0, 1
        self.uses_logs = False

    def _place(self, w, h):
        if self.x + w > 24:
            self.y += self.row_h
            self.x, self.row_h = 0, 0
        pos = {"x": self.x, "y": self.y, "w": w, "h": h}
        self.x += w
        self.row_h = max(self.row_h, h)
        return pos

    def row(self, title):
        if self.x:
            self.y += self.row_h
            self.x, self.row_h = 0, 0
        self.panels.append({"type": "row", "title": title, "collapsed": False, "id": self._id(),
                            "gridPos": {"x": 0, "y": self.y, "w": 24, "h": 1}, "panels": []})
        self.y += 1

    def _id(self):
        self.next_id += 1
        return self.next_id

    def add(self, panel, w, h):
        panel["id"] = self._id()
        panel["gridPos"] = self._place(w, h)
        self.panels.append(panel)

    def json(self):
        tmpl = []
        if self.uses_logs:
            tmpl.append({"current": {}, "description": "Datasource for logs", "includeAll": False,
                         "label": "Logs Datasource", "name": "DS_VICTORIALOGS", "options": [],
                         "query": "victoriametrics-logs-datasource", "refresh": 1, "regex": "",
                         "type": "datasource", "hide": 2})
        return {
            "uid": self.uid, "title": self.title, "description": self.description,
            "tags": [TAG], "editable": True, "graphTooltip": 1, "schemaVersion": 39,
            "time": {"from": "now-24h", "to": "now"}, "refresh": "1m", "timezone": "browser",
            "templating": {"list": tmpl}, "annotations": {"list": []},
            "links": [
                {"title": "Homelab overview", "type": "link", "url": "/d/homelab-overview", "icon": "dashboard"},
                {"title": "Apps", "type": "dashboards", "tags": [TAG], "asDropdown": True, "includeVars": False,
                 "keepTime": True},
            ],
            "panels": self.panels,
        }


def tgt(expr, legend="", instant=False, ref="A"):
    t = {"datasource": PROM, "expr": expr, "refId": ref, "legendFormat": legend, "range": not instant,
         "instant": instant, "editorMode": "code"}
    return t


def ltgt(expr, qtype, legend="", ref="A"):
    return {"datasource": LOGS, "expr": expr, "queryType": qtype, "legendFormat": legend, "refId": ref,
            "editorMode": "code"}


def stat(title, exprs, unit="none", thresholds=None, mappings=None, desc="", decimals=None, color_mode="value",
         text_mode="auto"):
    steps = thresholds or [{"color": "green", "value": None}]
    p = {"type": "stat", "title": title, "description": desc, "datasource": PROM,
         "targets": [tgt(e, l, True, chr(65 + i)) for i, (e, l) in enumerate(exprs)],
         "fieldConfig": {"defaults": {"unit": unit, "thresholds": {"mode": "absolute", "steps": steps},
                                      "mappings": mappings or [], "color": {"mode": "thresholds"}},
                         "overrides": []},
         "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                     "colorMode": color_mode, "graphMode": "none", "textMode": text_mode, "justifyMode": "auto",
                     "orientation": "auto"}}
    if decimals is not None:
        p["fieldConfig"]["defaults"]["decimals"] = decimals
    return p


def ts(title, exprs, unit="none", desc="", stack=False, fill=10, min0=True):
    p = {"type": "timeseries", "title": title, "description": desc, "datasource": PROM,
         "targets": [tgt(e, l, False, chr(65 + i)) for i, (e, l) in enumerate(exprs)],
         "fieldConfig": {"defaults": {"unit": unit, "custom": {"fillOpacity": fill, "lineWidth": 1, "showPoints": "never",
                                                               "stacking": {"mode": "normal" if stack else "none"}},
                                      "color": {"mode": "palette-classic"}},
                         "overrides": []},
         "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
                     "tooltip": {"mode": "multi", "sort": "desc"}}}
    if min0:
        p["fieldConfig"]["defaults"]["min"] = 0
    return p


def gauge_bars(title, expr, legend, unit="percentunit", maxv=1.0, desc=""):
    return {"type": "bargauge", "title": title, "description": desc, "datasource": PROM,
            "targets": [tgt(expr, legend, True)],
            "fieldConfig": {"defaults": {"unit": unit, "min": 0, "max": maxv,
                                         "thresholds": {"mode": "absolute", "steps": [
                                             {"color": "green", "value": None}, {"color": "yellow", "value": 0.75 * maxv},
                                             {"color": "red", "value": 0.9 * maxv}]},
                                         "color": {"mode": "thresholds"}}, "overrides": []},
            "options": {"orientation": "horizontal", "displayMode": "gradient", "showUnfilled": True,
                        "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False}}}


UPDOWN = [{"type": "value", "options": {"0": {"text": "DOWN", "color": "red"}, "1": {"text": "UP", "color": "green"}}}]
RED_GT0 = [{"color": "green", "value": None}, {"color": "red", "value": 1}]
YEL_GT0 = [{"color": "green", "value": None}, {"color": "yellow", "value": 1}]


# ---------------------------------------------------------------- standard sections
def health(b, ns, gatus=None, traefik=None):
    n = f'namespace=~"{ns}"'
    b.row("Health")
    if gatus:
        b.add(stat("Probe", [(f'min(gatus_results_endpoint_success{{name=~"{gatus}"}})', "")], mappings=UPDOWN,
                   thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}],
                   desc="Worst Gatus result across this stack's endpoints", color_mode="background"), 3, 4)
        b.add(stat("Probe uptime 7d", [(f'min(avg_over_time(gatus_results_endpoint_success{{name=~"{gatus}"}}[7d]))', "")],
                   unit="percentunit", decimals=2,
                   thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 0.99},
                               {"color": "green", "value": 0.999}]), 3, 4)
    b.add(stat("Pods ready", [(f'sum(kube_pod_status_ready{{{n},condition="true"}})', "")],
               thresholds=[{"color": "blue", "value": None}]), 3, 4)
    b.add(stat("Pods not ready",
               [(f'count((kube_pod_status_ready{{{n},condition="false"}} == 1) and on(namespace,pod) '
                 f'(kube_pod_status_phase{{{n},phase=~"Running|Pending"}} == 1)) or vector(0)', "")],
               thresholds=RED_GT0, color_mode="background"), 3, 4)
    b.add(stat("Restarts 24h", [(f'sum(increase(kube_pod_container_status_restarts_total{{{n}}}[24h])) or vector(0)', "")],
               thresholds=YEL_GT0, decimals=0), 3, 4)
    b.add(stat("OOMKilled (last exit)", [(f'sum(kube_pod_container_status_last_terminated_reason{{{n},reason="OOMKilled"}}) or vector(0)', "")],
               thresholds=RED_GT0, desc="Containers whose last termination was an OOM kill"), 3, 4)
    b.add(stat("Newest pod age", [(f'time() - max(kube_pod_start_time{{{n}}})', "")], unit="s",
               thresholds=[{"color": "blue", "value": None}], desc="Time since the last rollout or restart"), 3, 4)
    if traefik:
        s = f'exported_service=~"{traefik}"'
        b.add(stat("LAN req/s (Traefik)", [(f'sum(rate(traefik_service_requests_total{{{s}}}[5m])) or vector(0)', "")],
                   unit="reqps", thresholds=[{"color": "blue", "value": None}]), 3, 4)
        b.add(stat("5xx ratio 1h", [(f'(sum(rate(traefik_service_requests_total{{{s},code=~"5.."}}[1h])) or vector(0)) / '
                                     f'sum(rate(traefik_service_requests_total{{{s}}}[1h]))', "")],
                   unit="percentunit", decimals=2,
                   thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 0.01},
                               {"color": "red", "value": 0.05}]), 3, 4)
    avail = stat("Workload availability",
                 [(f'label_replace(kube_deployment_status_replicas_available{{{n}}} / kube_deployment_spec_replicas{{{n}}}, "workload", "$1", "deployment", "(.*)")', "{{workload}}"),
                  (f'label_replace(kube_statefulset_status_replicas_ready{{{n}}} / kube_statefulset_replicas{{{n}}}, "workload", "$1", "statefulset", "(.*)")', "{{workload}}"),
                  (f'label_replace(kube_daemonset_status_number_available{{{n}}} / kube_daemonset_status_desired_number_scheduled{{{n}}}, "workload", "$1", "daemonset", "(.*)")', "{{workload}}")],
                 unit="percentunit",
                 thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 0.5}, {"color": "green", "value": 1}],
                 mappings=[{"type": "special", "options": {"match": "nan", "result": {"text": "scaled to 0", "color": "blue"}}}],
                 desc="Available / desired replicas per Deployment, StatefulSet and DaemonSet", color_mode="background",
                 text_mode="value_and_name")
    b.add(avail, 24, 4)


def traffic(b, traefik):
    s = f'exported_service=~"{traefik}"'
    b.row("Traffic (via Traefik — LAN and *.local; Cloudflare-tunnel traffic bypasses it)")
    b.add(ts("Requests by status", [(f'sum by (code) (rate(traefik_service_requests_total{{{s}}}[5m]))', "{{code}}")],
             unit="reqps", stack=True), 8, 8)
    b.add(ts("Latency", [
        (f'histogram_quantile(0.5, sum by (le) (rate(traefik_service_request_duration_seconds_bucket{{{s}}}[5m])))', "p50"),
        (f'histogram_quantile(0.95, sum by (le) (rate(traefik_service_request_duration_seconds_bucket{{{s}}}[5m])))', "p95")],
        unit="s"), 8, 8)
    b.add(ts("Bandwidth", [(f'sum(rate(traefik_service_responses_bytes_total{{{s}}}[5m]))', "served"),
                           (f'sum(rate(traefik_service_requests_bytes_total{{{s}}}[5m]))', "received")],
             unit="Bps"), 8, 8)


def resources(b, ns):
    n = f'namespace=~"{ns}"'
    b.row("Resources")
    b.add(ts("CPU by pod", [(f'sum by (pod) (rate(container_cpu_usage_seconds_total{{{n},container!="",container!="POD"}}[5m]))', "{{pod}}"),
                            (f'sum(kube_pod_container_resource_limits{{{n},resource="cpu"}})', "limit (sum)")],
             unit="short", desc="Cores", stack=False), 12, 8)
    b.add(ts("Memory by pod (working set)", [(f'sum by (pod) (container_memory_working_set_bytes{{{n},container!="",container!="POD"}})', "{{pod}}"),
                                             (f'sum(kube_pod_container_resource_limits{{{n},resource="memory"}})', "limit (sum)")],
             unit="bytes"), 12, 8)
    b.add(ts("Network by pod", [(f'sum by (pod) (rate(container_network_receive_bytes_total{{{n},interface="eth0"}}[5m]))', "{{pod}} rx"),
                                (f'-sum by (pod) (rate(container_network_transmit_bytes_total{{{n},interface="eth0"}}[5m]))', "{{pod}} tx")],
             unit="Bps", desc="Receive up, transmit down; host-network pods excluded", min0=False), 12, 8)
    b.add(gauge_bars("Volume usage", f'max by (persistentvolumeclaim) (kubelet_volume_stats_used_bytes{{{n}}} / kubelet_volume_stats_capacity_bytes{{{n}}})',
                     "{{persistentvolumeclaim}}"), 12, 8)


def logs(b, ns):
    b.uses_logs = True
    sf = f'_stream:{{kubernetes.pod_namespace=~"{ns}"}}'
    b.row("Logs (VictoriaLogs)")
    p = {"type": "timeseries", "title": "Log lines by pod", "datasource": LOGS,
         "targets": [ltgt(f'{sf} | stats by (kubernetes.pod_name) count() lines', "statsRange", "{{kubernetes.pod_name}}")],
         "fieldConfig": {"defaults": {"unit": "short", "custom": {"drawStyle": "bars", "fillOpacity": 60,
                                                                  "stacking": {"mode": "normal"}},
                                      "color": {"mode": "palette-classic"}}, "overrides": []},
         "options": {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": True}, "tooltip": {"mode": "multi"}}}
    b.add(p, 12, 8)
    e = json.loads(json.dumps(p))
    e["title"] = "Error-looking lines by pod"
    e["description"] = "Lines matching error/fatal/panic/exception/traceback (case-insensitive)"
    e["targets"] = [ltgt(f'{sf} {ERR} | stats by (kubernetes.pod_name) count() lines', "statsRange", "{{kubernetes.pod_name}}")]
    b.add(e, 12, 8)
    b.add({"type": "logs", "title": "Recent error-looking lines", "datasource": LOGS,
           "targets": [ltgt(f'{sf} {ERR} | sort by (_time) desc | limit 200', "range")],
           "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True}}, 24, 10)


def gatus_detail(b, gatus):
    g = f'name=~"{gatus}"'
    b.add(ts("Probe response time", [(f'max by (name) (gatus_results_duration_seconds{{{g}}})', "{{name}}")], unit="s"), 12, 7)
    b.add(ts("Probe result", [(f'min by (name) (gatus_results_endpoint_success{{{g}}})', "{{name}}")], unit="bool_on_off",
             fill=0), 12, 7)


def app(uid, title, desc, ns, gatus=None, traefik=None, extras=None):
    b = Board(uid, title, desc)
    health(b, ns, gatus, traefik)
    if gatus:
        gatus_detail(b, gatus)
    if extras:
        extras(b)
    if traefik:
        traffic(b, traefik)
    resources(b, ns)
    logs(b, ns)
    return b


# ---------------------------------------------------------------- app-specific extras
def x_authentik(b):
    b.row("Authentik")
    b.add(stat("Outposts connected", [('sum(authentik_outposts_connected)', "")], thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}]), 4, 4)
    b.add(stat("Tasks queued", [('sum(authentik_tasks_queued)', "")], thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 20}]), 4, 4)
    b.add(stat("Task workers", [('sum(authentik_tasks_workers)', "")], thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}]), 4, 4)
    b.add(stat("LDAP rejects 24h", [('sum(increase(authentik_outpost_ldap_requests_rejected_total[24h])) or vector(0)', "")], thresholds=YEL_GT0), 4, 4)
    b.add(stat("Flow plans 24h", [('sum(increase(authentik_flows_plan_time_count[24h]))', "")], decimals=0, thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Policy runs 24h", [('sum(increase(authentik_policies_execution_time_count[24h]))', "")], decimals=0, thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(ts("Flow executions by flow", [('sum by (flow) (rate(authentik_flows_plan_time_count[15m]))', "{{flow}}")], unit="ops"), 12, 8)
    b.add(ts("Outpost proxy requests", [('sum by (outpost_name) (rate(authentik_outpost_proxy_request_duration_seconds_count[5m]))', "{{outpost_name}} proxy"),
                                        ('sum by (outpost_name) (rate(authentik_outpost_ldap_request_duration_seconds_count[5m]))', "{{outpost_name}} ldap")], unit="reqps"), 12, 8)


def x_sabnzbd(b):
    b.row("SABnzbd")
    b.add(stat("Status", [('max(sabnzbd_paused)', "")], mappings=[{"type": "value", "options": {"0": {"text": "Running", "color": "green"}, "1": {"text": "Paused", "color": "yellow"}}}], color_mode="background"), 4, 4)
    b.add(stat("Queue", [('sum(sabnzbd_queue_length)', "")], thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Remaining", [('sum(sabnzbd_remaining_bytes)', "")], unit="bytes", thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Downloaded 24h", [('sum(increase(sabnzbd_downloaded_bytes[24h]))', "")], unit="bytes", thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Article success 24h", [('sum(increase(sabnzbd_server_articles_success[24h])) / sum(increase(sabnzbd_server_articles_total[24h]))', "")],
               unit="percentunit", decimals=1, thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 0.9}, {"color": "green", "value": 0.98}]), 4, 4)
    b.add(stat("Download disk used", [('max(sabnzbd_disk_used_bytes / sabnzbd_disk_total_bytes)', "")], unit="percentunit",
               thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 0.8}, {"color": "red", "value": 0.9}]), 4, 4)
    b.add(ts("Download speed", [('sum(sabnzbd_speed_bps)', "speed")], unit="Bps"), 12, 8)
    b.add(ts("Downloaded by server", [('sum by (server) (rate(sabnzbd_server_downloaded_bytes[15m]))', "{{server}}")], unit="Bps", stack=True), 12, 8)


def x_falco(b):
    b.row("Falco")
    b.add(stat("Rule matches 24h", [('sum(increase(falcosecurity_falco_rules_matches_total[24h])) or vector(0)', "")], decimals=0, thresholds=YEL_GT0), 6, 4)
    b.add(stat("Kernel event drops 24h", [('sum(increase(falcosecurity_scap_n_drops_total[24h])) or vector(0)', "")], decimals=0, thresholds=YEL_GT0), 6, 4)
    b.add(stat("Output queue drops 24h", [('sum(increase(falcosecurity_falco_outputs_queue_num_drops_total[24h])) or vector(0)', "")], decimals=0, thresholds=RED_GT0), 6, 4)
    b.add(stat("Events/s", [('sum(rate(falcosecurity_scap_n_evts_total[5m]))', "")], unit="short", thresholds=[{"color": "blue", "value": None}]), 6, 4)
    b.add(ts("Rule matches by rule", [('sum by (rule_name, priority) (increase(falcosecurity_falco_rules_matches_total[$__interval]))', "{{priority}} {{rule_name}}")], stack=True), 24, 9)
    b.add(ts("Events per node", [('sum by (hostname) (rate(falcosecurity_scap_n_evts_total[5m]))', "{{hostname}}")]), 12, 7)
    b.add(ts("Drops per node", [('sum by (hostname) (rate(falcosecurity_scap_n_drops_total[5m]))', "{{hostname}}")]), 12, 7)


def x_volsync(b):
    b.row("VolSync (restic → B2)")
    b.add(stat("Out of sync", [('sum(volsync_volume_out_of_sync) or vector(0)', "")], thresholds=RED_GT0, color_mode="background"), 6, 4)
    b.add(stat("Missed intervals 7d", [('sum(increase(volsync_missed_intervals_total[7d])) or vector(0)', "")], thresholds=YEL_GT0, decimals=0), 6, 4)
    b.add(stat("Reconcile errors 24h", [('sum(increase(controller_runtime_reconcile_errors_total{job="volsync-metrics"}[24h])) or vector(0)', "")], thresholds=YEL_GT0, decimals=0), 6, 4)
    b.add(stat("Replications", [('count(volsync_volume_out_of_sync)', "")], thresholds=[{"color": "blue", "value": None}]), 6, 4)
    b.add(ts("Last sync duration", [('max by (obj_name, obj_namespace, role) (volsync_sync_duration_seconds{quantile="1"}) or max by (obj_name, obj_namespace, role) (volsync_sync_duration_seconds)', "{{obj_namespace}}/{{obj_name}} {{role}}")], unit="s"), 12, 8)
    b.add(ts("Out of sync by replication", [('max by (obj_name, obj_namespace) (volsync_volume_out_of_sync)', "{{obj_namespace}}/{{obj_name}}")], fill=0), 12, 8)
    b.row("CloudNativePG clusters (pod health; per-cluster detail is on each app's dashboard)")
    b.add(stat("Postgres pods ready", [('sum by (namespace) (kube_pod_status_ready{condition="true", pod=~".*-postgres-[0-9]+"})', "{{namespace}}")],
               thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}], text_mode="value_and_name"), 12, 4)
    b.add(gauge_bars("Postgres volume usage", 'max by (namespace, persistentvolumeclaim) (kubelet_volume_stats_used_bytes{persistentvolumeclaim=~".*-postgres-[0-9]+.*"} / kubelet_volume_stats_capacity_bytes{persistentvolumeclaim=~".*-postgres-[0-9]+.*"})',
                     "{{namespace}}/{{persistentvolumeclaim}}"), 12, 8)


def x_kubevirt(b):
    b.row("Virtual machines (virt-launcher pods)")
    vm = 'pod=~"virt-launcher-.*"'
    b.add(stat("VMs running", [(f'count(kube_pod_status_phase{{{vm},phase="Running"}} == 1) by (namespace)', "{{namespace}}")],
               thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}], text_mode="value_and_name"), 8, 4)
    b.add(stat("CDI ready", [('min(kubevirt_cdi_cr_ready)', "")], mappings=[{"type": "value", "options": {"0": {"text": "NOT READY", "color": "red"}, "1": {"text": "Ready", "color": "green"}}}], color_mode="background"), 8, 4)
    b.add(stat("DataVolumes pending", [('sum(kubevirt_cdi_datavolume_pending) or vector(0)', "")], thresholds=YEL_GT0), 8, 4)
    b.add(ts("VM CPU", [(f'sum by (namespace) (rate(container_cpu_usage_seconds_total{{{vm},container="compute"}}[5m]))', "{{namespace}}")], unit="short", desc="Cores used by the QEMU process"), 8, 8)
    b.add(ts("VM memory", [(f'sum by (namespace) (container_memory_working_set_bytes{{{vm},container="compute"}})', "{{namespace}}")], unit="bytes"), 8, 8)
    b.add(ts("VM network (pod NIC)", [(f'sum by (namespace) (rate(container_network_receive_bytes_total{{{vm},interface="eth0"}}[5m]))', "{{namespace}} rx"),
                                     (f'-sum by (namespace) (rate(container_network_transmit_bytes_total{{{vm},interface="eth0"}}[5m]))', "{{namespace}} tx")], unit="Bps", min0=False), 8, 8)


def x_oracle(b):
    o = 'job="oracle-node"'
    nic = 'device="enp0s6"'
    b.row("Oracle VPS jumphosts (node-exporter over WireGuard)")
    b.add(stat("Host up", [(f'up{{{o}}}', "{{instance}}")], mappings=UPDOWN, color_mode="background", text_mode="value_and_name",
               thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}]), 8, 4)
    b.add(stat("Egress last 30d (all hosts)", [(f'sum(increase(node_network_transmit_bytes_total{{{o},{nic}}}[30d]))', "")], unit="bytes",
               desc="OCI free egress is 10 TB/month per tenancy",
               thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 8e12}, {"color": "red", "value": 10e12}]), 8, 4)
    b.add(stat("Uptime", [(f'time() - node_boot_time_seconds{{{o}}}', "{{instance}}")], unit="s", text_mode="value_and_name",
               thresholds=[{"color": "blue", "value": None}]), 8, 4)
    b.add(ts("Egress (public NIC)", [(f'sum by (instance) (rate(node_network_transmit_bytes_total{{{o},{nic}}}[5m])) * 8', "{{instance}}")], unit="bps", stack=True), 12, 8)
    b.add(gauge_bars("Egress last 30d by host", f'sum by (instance) (increase(node_network_transmit_bytes_total{{{o},{nic}}}[30d]))', "{{instance}}", unit="bytes", maxv=10e12), 12, 8)
    b.add(ts("CPU busy", [(f'1 - avg by (instance) (rate(node_cpu_seconds_total{{{o},mode="idle"}}[5m]))', "{{instance}}")], unit="percentunit"), 8, 8)
    b.add(ts("Memory used", [(f'1 - node_memory_MemAvailable_bytes{{{o}}} / node_memory_MemTotal_bytes{{{o}}}', "{{instance}}")], unit="percentunit"), 8, 8)
    b.add(gauge_bars("Root disk used", f'1 - node_filesystem_avail_bytes{{{o},mountpoint="/"}} / node_filesystem_size_bytes{{{o},mountpoint="/"}}', "{{instance}}"), 8, 8)


def chain(*fns):
    return lambda b: [f(b) for f in fns]


def x_cnpg(cluster):
    def f(b):
        c = f'job="{cluster}-metrics"'
        b.row(f"Postgres ({cluster}, CloudNativePG)")
        b.add(stat("Instances up", [(f'sum(cnpg_collector_up{{{c}}})', "")], thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}]), 4, 4)
        b.add(stat("Streaming replicas", [(f'max(cnpg_pg_replication_streaming_replicas{{{c}}})', "")], thresholds=[{"color": "blue", "value": None}]), 4, 4)
        b.add(stat("Max replication lag", [(f'max(cnpg_pg_replication_lag{{{c}}}) or vector(0)', "")], unit="s",
                   thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 30}, {"color": "red", "value": 300}]), 4, 4)
        b.add(stat("Since last WAL archive", [(f'min(cnpg_pg_stat_archiver_seconds_since_last_archival{{{c}}})', "")], unit="s",
                   thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 86400}, {"color": "red", "value": 3 * 86400}]), 4, 4)
        b.add(stat("Last backup age", [(f'time() - max(barman_cloud_cloudnative_pg_io_last_available_backup_timestamp{{{c}}} > 0)', "")], desc="Backups run through the barman-cloud plugin", unit="s",
                   thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 36 * 3600}, {"color": "red", "value": 72 * 3600}]), 4, 4)
        b.add(stat("Archive failures 24h", [(f'max(increase(cnpg_pg_stat_archiver_failed_count{{{c}}}[24h])) or vector(0)', "")], thresholds=RED_GT0, decimals=0), 4, 4)
        b.add(ts("Database size", [(f'max by (datname) (cnpg_pg_database_size_bytes{{{c},datname!~"template.*|postgres"}})', "{{datname}}")], unit="bytes"), 8, 8)
        b.add(ts("Connections", [(f'sum by (pod) (cnpg_backends_total{{{c}}})', "{{pod}}"),
                                 (f'sum(cnpg_backends_waiting_total{{{c}}})', "waiting")]), 8, 8)
        b.add(ts("Transactions", [(f'sum by (pod) (rate(cnpg_pg_stat_database_xact_commit{{{c}}}[5m]))', "{{pod}} commit"),
                                  (f'sum by (pod) (rate(cnpg_pg_stat_database_xact_rollback{{{c}}}[5m]))', "{{pod}} rollback")], unit="ops"), 8, 8)
    return f


def x_immich(b):
    b.row("Immich jobs")
    b.add(stat("Users", [('max(immich_users_total)', "")], thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Active jobs", [('sum({__name__=~"immich_queues_.*_active"})', "")], thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Thumbnails 24h", [('sum(increase(immich_jobs_asset_generate_thumbnails_success_total[24h]))', "")], decimals=0, thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Smart search 24h", [('sum(increase(immich_jobs_smart_search_success_total[24h]))', "")], decimals=0, thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Faces detected 24h", [('sum(increase(immich_jobs_asset_detect_faces_success_total[24h]))', "")], decimals=0, thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("OCR 24h", [('sum(increase(immich_jobs_ocr_success_total[24h]))', "")], decimals=0, thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(ts("Active jobs by queue", [('label_replace(sum by (__name__) ({__name__=~"immich_queues_.*_active"}), "queue", "$1", "__name__", "immich_queues_(.*)_active")', "{{queue}}")], stack=True), 12, 8)
    b.add(ts("Completed jobs", [('label_replace(sum by (__name__) (rate({__name__=~"immich_jobs_.*_success_total"}[15m])), "job", "$1", "__name__", "immich_jobs_(.*)_success_total")', "{{job}}")], unit="ops", stack=True), 12, 8)


def x_frigate(b):
    f = 'namespace="frigate"'
    b.row("Frigate")
    b.add(stat("Cameras", [(f'count(frigate_camera_fps{{{f}}})', "")], thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Detection FPS", [(f'sum(frigate_detection_total_fps{{{f}}})', "")], decimals=1, thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Inference", [(f'max(frigate_detector_inference_speed_seconds{{{f}}})', "")], unit="s",
               thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 0.05}, {"color": "red", "value": 0.1}]), 4, 4)
    b.add(stat("Skipped FPS", [(f'sum(frigate_skipped_fps{{{f}}})', "")], decimals=1, thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 1}]), 4, 4)
    b.add(stat("Recordings storage", [(f'max(frigate_storage_used_bytes{{{f}}} / frigate_storage_total_bytes{{{f}}})', "")], unit="percentunit",
               thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 0.8}, {"color": "red", "value": 0.9}]), 4, 4)
    b.add(stat("Frigate uptime", [(f'max(frigate_service_uptime_seconds{{{f}}})', "")], unit="s", thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(ts("Camera FPS", [(f'sum by (camera_name) (frigate_camera_fps{{{f}}})', "{{camera_name}} camera"),
                            (f'sum by (camera_name) (frigate_process_fps{{{f}}})', "{{camera_name}} process")]), 8, 8)
    b.add(ts("Detector inference", [(f'max by (name) (frigate_detector_inference_speed_seconds{{{f}}})', "{{name}}")], unit="s"), 8, 8)
    b.add(ts("Events", [(f'sum by (camera, label) (increase(frigate_camera_events_total{{{f}}}[$__interval]))', "{{camera}} {{label}}")], stack=True), 8, 8)


def x_garage(b):
    b.row("Garage")
    b.add(stat("Cluster healthy", [('min(cluster_healthy{job="garage-metrics"})', "")], mappings=[{"type": "value", "options": {"0": {"text": "UNHEALTHY", "color": "red"}, "1": {"text": "Healthy", "color": "green"}}}], color_mode="background"), 4, 4)
    b.add(stat("Disk free", [('min(garage_local_disk_avail{job="garage-metrics"} / garage_local_disk_total{job="garage-metrics"})', "")], unit="percentunit",
               thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 0.1}, {"color": "green", "value": 0.2}]), 4, 4)
    b.add(stat("Resync queue", [('sum(block_resync_queue_length{job="garage-metrics"})', "")], thresholds=YEL_GT0), 4, 4)
    b.add(stat("Resync errored blocks", [('sum(block_resync_errored_blocks{job="garage-metrics"})', "")], thresholds=RED_GT0), 4, 4)
    b.add(stat("S3 errors 24h", [('sum(increase(api_s3_error_counter[24h])) or vector(0)', "")], decimals=0, thresholds=YEL_GT0), 4, 4)
    b.add(stat("Written 24h", [('sum(increase(block_bytes_written{job="garage-metrics"}[24h]))', "")], unit="bytes", thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(ts("S3 requests by endpoint", [('sum by (api_endpoint) (rate(api_s3_request_counter[5m]))', "{{api_endpoint}}")], unit="reqps", stack=True), 8, 8)
    b.add(ts("S3 latency p95", [('histogram_quantile(0.95, sum by (le, api_endpoint) (rate(api_s3_request_duration_bucket[5m])))', "{{api_endpoint}}")], unit="s"), 8, 8)
    b.add(ts("Block I/O", [('sum(rate(block_bytes_written{job="garage-metrics"}[5m]))', "written"),
                           ('sum(rate(block_bytes_read{job="garage-metrics"}[5m]))', "read")], unit="Bps"), 8, 8)


def x_cloudflared(b):
    j = 'job=~"controlled-cloudflared-connector-headless|cloudflare-tunnel-remote-metrics"'
    b.row("cloudflared")
    b.add(stat("Edge connections", [(f'sum by (namespace) (cloudflared_tunnel_ha_connections{{{j}}})', "{{namespace}}")], text_mode="value_and_name",
               thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 1}, {"color": "green", "value": 4}], desc="Each connector should hold 4"), 12, 4)
    b.add(stat("Request errors 24h", [(f'sum by (namespace) (increase(cloudflared_tunnel_request_errors{{{j}}}[24h]))', "{{namespace}}")], text_mode="value_and_name", decimals=0, thresholds=YEL_GT0), 12, 4)
    b.add(ts("Requests", [(f'sum by (namespace) (rate(cloudflared_tunnel_total_requests{{{j}}}[5m]))', "{{namespace}}")], unit="reqps"), 8, 8)
    b.add(ts("Responses by status", [(f'sum by (status_code) (rate(cloudflared_tunnel_response_by_code{{{j}}}[5m]))', "{{status_code}}")], unit="reqps", stack=True), 8, 8)
    b.add(ts("Edge RTT", [(f'max by (namespace, conn_index) (quic_client_smoothed_rtt{{{j}}})', "{{namespace}} #{{conn_index}}")], unit="ms"), 8, 8)


def x_lb_dns(b):
    b.row("MetalLB")
    b.add(stat("LB IPs in use", [('sum(metallb_allocator_addresses_in_use_total)', "")], thresholds=[{"color": "blue", "value": None}]), 6, 4)
    b.add(stat("LB IPs free", [('sum(metallb_allocator_addresses_total) - sum(metallb_allocator_addresses_in_use_total)', "")],
               thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 1}, {"color": "green", "value": 3}]), 6, 4)
    b.add(stat("Config stale", [('max(metallb_k8s_client_config_stale_bool)', "")], mappings=[{"type": "value", "options": {"0": {"text": "OK", "color": "green"}, "1": {"text": "STALE", "color": "red"}}}], color_mode="background"), 6, 4)
    b.add(stat("Announced services", [('count(count by (service) (metallb_speaker_announced))', "")], thresholds=[{"color": "blue", "value": None}]), 6, 4)
    b.add(ts("Announcements by node", [('sum by (node) (metallb_speaker_announced)', "{{node}}")], fill=0), 12, 8)
    b.add(ts("Pool usage", [('sum by (pool) (metallb_allocator_addresses_in_use_total)', "{{pool}} used"), ('sum by (pool) (metallb_allocator_addresses_total)', "{{pool}} size")], fill=0), 12, 8)
    b.row("external-dns (OPNsense Unbound)")
    b.add(stat("Since last sync", [('time() - max(external_dns_controller_last_sync_timestamp_seconds)', "")], unit="s",
               thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 600}, {"color": "red", "value": 1800}]), 6, 4)
    b.add(stat("Records (source)", [('sum(external_dns_source_endpoints_total)', "")], thresholds=[{"color": "blue", "value": None}]), 6, 4)
    b.add(stat("Apply errors 24h", [('sum(increase(external_dns_webhook_provider_applychanges_errors_total[24h])) or vector(0)', "")], decimals=0, thresholds=RED_GT0), 6, 4)
    b.add(stat("Source/registry errors 24h", [('sum(increase(external_dns_source_errors_total[24h])) + sum(increase(external_dns_registry_errors_total[24h])) or vector(0)', "")], decimals=0, thresholds=YEL_GT0), 6, 4)
    b.add(ts("Webhook calls", [('sum(rate(external_dns_webhook_provider_records_requests_total[15m]))', "records"),
                               ('sum(rate(external_dns_webhook_provider_applychanges_requests_total[15m]))', "apply"),
                               ('sum(rate(external_dns_webhook_provider_applychanges_errors_total[15m]))', "apply errors")], unit="ops"), 12, 8)
    b.add(ts("Endpoints", [('sum(external_dns_source_endpoints_total)', "source"), ('sum(external_dns_registry_endpoints_total)', "registry")], fill=0), 12, 8)


def x_vmi(b):
    v = 'job="kubevirt-prometheus-metrics"'
    b.row("VM guests (KubeVirt metrics)")
    b.add(ts("Guest CPU", [(f'sum by (name) (rate(kubevirt_vmi_cpu_usage_seconds_total{{{v}}}[5m]))', "{{name}}")], unit="short", desc="Cores"), 8, 8)
    b.add(ts("Guest memory used", [(f'max by (name) (kubevirt_vmi_memory_used_bytes{{{v}}})', "{{name}} used"),
                                   (f'max by (name) (kubevirt_vmi_memory_domain_bytes{{{v}}})', "{{name}} assigned")], unit="bytes", fill=0), 8, 8)
    b.add(gauge_bars("Guest filesystems", f'max by (name, disk_name, mount_point) (kubevirt_vmi_filesystem_used_bytes{{{v}}} / kubevirt_vmi_filesystem_capacity_bytes{{{v}}})',
                     "{{name}} {{mount_point}}"), 8, 8)
    b.add(ts("Disk I/O", [(f'sum by (name) (rate(kubevirt_vmi_storage_read_traffic_bytes_total{{{v}}}[5m]))', "{{name}} read"),
                          (f'-sum by (name) (rate(kubevirt_vmi_storage_write_traffic_bytes_total{{{v}}}[5m]))', "{{name}} write")], unit="Bps", min0=False), 12, 8)
    b.add(ts("Guest network (all NICs)", [(f'sum by (name) (rate(kubevirt_vmi_network_receive_bytes_total{{{v}}}[5m]))', "{{name}} rx"),
                                          (f'-sum by (name) (rate(kubevirt_vmi_network_transmit_bytes_total{{{v}}}[5m]))', "{{name}} tx")], unit="Bps", min0=False), 12, 8)


def x_arr(b):
    b.row("Sonarr / Radarr / Prowlarr (exportarr)")
    b.add(stat("Health issues", [('sum by (job) (sonarr_system_health_issues or radarr_system_health_issues or prowlarr_system_health_issues)', "{{job}}")],
               text_mode="value_and_name", thresholds=YEL_GT0), 8, 4)
    b.add(stat("Missing", [('sum(sonarr_episode_missing_total)', "episodes"), ('sum(radarr_movie_missing_total)', "movies")], text_mode="value_and_name",
               thresholds=[{"color": "blue", "value": None}]), 8, 4)
    b.add(stat("Library", [('sum(sonarr_series_total)', "series"), ('sum(radarr_movie_total)', "movies")], text_mode="value_and_name",
               thresholds=[{"color": "blue", "value": None}]), 8, 4)
    b.add(gauge_bars("Root folder free space", 'min by (job, path) (sonarr_rootfolder_freespace_bytes or radarr_rootfolder_freespace_bytes)', "{{job}} {{path}}",
                     unit="bytes", maxv=2e12), 8, 8)
    b.panels[-1]["fieldConfig"]["defaults"]["thresholds"]["steps"] = [{"color": "red", "value": None}, {"color": "yellow", "value": 100e9}, {"color": "green", "value": 500e9}]
    b.add(ts("Prowlarr queries by indexer", [('sum by (indexer) (increase(prowlarr_indexer_queries_total[1h]))', "{{indexer}}")], stack=True), 8, 8)
    b.add(ts("Prowlarr failures by indexer", [('sum by (indexer) (increase(prowlarr_indexer_failed_queries_total[1h]))', "{{indexer}}")], stack=True), 8, 8)


# ---------------------------------------------------------------- special boards
def gatus_board():
    b = Board("gatus-status", "Gatus — endpoint status", "Every Gatus endpoint: up/down, uptime, latency and TLS expiry.")
    b.row("Now")
    b.add(stat("Endpoints down", [('count(gatus_results_endpoint_success == 0) or vector(0)', "")], thresholds=RED_GT0, color_mode="background"), 4, 4)
    b.add(stat("Endpoints", [('count(gatus_results_endpoint_success)', "")], thresholds=[{"color": "blue", "value": None}]), 4, 4)
    b.add(stat("Lowest 7d uptime", [('min(avg_over_time(gatus_results_endpoint_success[7d]))', "")], unit="percentunit", decimals=2,
               thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 0.99}, {"color": "green", "value": 0.999}]), 4, 4)
    b.add(stat("Soonest cert expiry", [('min(gatus_results_certificate_expiration_seconds > 0)', "")], unit="s",
               thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 7 * 86400}, {"color": "green", "value": 14 * 86400}]), 4, 4)
    b.add(stat("Gatus pod ready", [('sum(kube_pod_status_ready{namespace="status",condition="true"})', "")], thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}]), 4, 4)
    b.add(stat("Gatus restarts 24h", [('sum(increase(kube_pod_container_status_restarts_total{namespace="status"}[24h])) or vector(0)', "")], thresholds=YEL_GT0, decimals=0), 4, 4)
    b.add(stat("Status by endpoint", [('min by (group, name) (gatus_results_endpoint_success)', "{{group}} / {{name}}")], mappings=UPDOWN,
               color_mode="background", text_mode="value_and_name", thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}]), 24, 8)
    b.add(gauge_bars("Uptime 7d", 'min by (name) (avg_over_time(gatus_results_endpoint_success[7d]))', "{{name}}"), 12, 12)
    b.panels[-1]["fieldConfig"]["defaults"]["thresholds"]["steps"] = [{"color": "red", "value": None}, {"color": "yellow", "value": 0.99}, {"color": "green", "value": 0.999}]
    b.panels[-1]["fieldConfig"]["defaults"]["min"] = 0.9
    b.add(gauge_bars("TLS certificate expiry", 'min by (name) (gatus_results_certificate_expiration_seconds > 0)', "{{name}}", unit="s", maxv=90 * 86400), 12, 12)
    b.panels[-1]["fieldConfig"]["defaults"]["thresholds"]["steps"] = [{"color": "red", "value": None}, {"color": "yellow", "value": 7 * 86400}, {"color": "green", "value": 14 * 86400}]
    b.row("History")
    b.add(ts("Response time", [('max by (name) (gatus_results_duration_seconds)', "{{name}}")], unit="s"), 24, 9)
    b.add(ts("Failures per hour", [('sum by (name) (increase(gatus_results_total{success="false"}[1h])) > 0', "{{name}}")], stack=True), 24, 8)
    return b


def overview_board():
    b = Board("homelab-overview", "Homelab overview", "Every namespace at a glance. Use the Apps dropdown for each stack's dashboard.")
    b.row("Cluster")
    b.add(stat("Pods not ready", [('count((kube_pod_status_ready{condition="false"} == 1) and on(namespace,pod) (kube_pod_status_phase{phase=~"Running|Pending"} == 1)) or vector(0)', "")], thresholds=RED_GT0, color_mode="background"), 4, 4)
    b.add(stat("Restarts 24h", [('sum(increase(kube_pod_container_status_restarts_total[24h]))', "")], thresholds=[{"color": "green", "value": None}, {"color": "yellow", "value": 5}], decimals=0), 4, 4)
    b.add(stat("Scrape targets down", [('count(up == 0) or vector(0)', "")], thresholds=RED_GT0, color_mode="background"), 4, 4)
    b.add(stat("Gatus endpoints down", [('count(gatus_results_endpoint_success == 0) or vector(0)', "")], thresholds=RED_GT0, color_mode="background"), 4, 4)
    b.add(stat("Firing alerts", [('count(ALERTS{alertstate="firing",alertname!="Watchdog"}) or vector(0)', "")], thresholds=YEL_GT0), 4, 4)
    b.add(stat("Degraded workloads", [('count(((kube_deployment_spec_replicas - kube_deployment_status_replicas_available) > 0) or ((kube_statefulset_replicas - kube_statefulset_status_replicas_ready) > 0)) or vector(0)', "")], thresholds=RED_GT0, color_mode="background"), 4, 4)
    queries = [
        ('sum by (namespace) (kube_pod_status_ready{condition="true"})', "Ready"),
        ('count by (namespace) ((kube_pod_status_ready{condition="false"} == 1) and on(namespace,pod) (kube_pod_status_phase{phase=~"Running|Pending"} == 1))', "Not ready"),
        ('sum by (namespace) (increase(kube_pod_container_status_restarts_total[24h]))', "Restarts 24h"),
        ('sum by (namespace) (rate(container_cpu_usage_seconds_total{container!="",container!="POD"}[5m]))', "CPU cores"),
        ('sum by (namespace) (container_memory_working_set_bytes{container!="",container!="POD"})', "Memory"),
        ('sum by (namespace) (rate(container_network_transmit_bytes_total{interface="eth0"}[5m]))', "Net out"),
        ('max by (namespace) (kubelet_volume_stats_used_bytes / kubelet_volume_stats_capacity_bytes)', "Fullest PVC"),
    ]
    table = {"type": "table", "title": "Namespaces", "datasource": PROM,
             "targets": [dict(tgt(q, "", True, chr(65 + i)), format="table") for i, (q, _) in enumerate(queries)],
             "transformations": [
                 {"id": "merge", "options": {}},
                 {"id": "organize", "options": {"excludeByName": {"Time": True},
                                                "renameByName": {f"Value #{chr(65 + i)}": name for i, (_, name) in enumerate(queries)},
                                                "indexByName": {"namespace": 0}}},
                 {"id": "sortBy", "options": {"sort": [{"field": "Not ready", "desc": True}]}}],
             "fieldConfig": {"defaults": {"custom": {"align": "auto", "cellOptions": {"type": "auto"}}}, "overrides": [
                 {"matcher": {"id": "byName", "options": "Not ready"}, "properties": [
                     {"id": "custom.cellOptions", "value": {"type": "color-background"}},
                     {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": "transparent", "value": None}, {"color": "red", "value": 1}]}}]},
                 {"matcher": {"id": "byName", "options": "Restarts 24h"}, "properties": [
                     {"id": "decimals", "value": 0},
                     {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                     {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": "text", "value": None}, {"color": "yellow", "value": 1}]}}]},
                 {"matcher": {"id": "byName", "options": "CPU cores"}, "properties": [{"id": "decimals", "value": 3}]},
                 {"matcher": {"id": "byName", "options": "Memory"}, "properties": [{"id": "unit", "value": "bytes"}]},
                 {"matcher": {"id": "byName", "options": "Net out"}, "properties": [{"id": "unit", "value": "Bps"}]},
                 {"matcher": {"id": "byName", "options": "Fullest PVC"}, "properties": [
                     {"id": "unit", "value": "percentunit"},
                     {"id": "custom.cellOptions", "value": {"type": "gauge", "mode": "basic"}}, {"id": "min", "value": 0}, {"id": "max", "value": 1},
                     {"id": "thresholds", "value": {"mode": "absolute", "steps": [{"color": "green", "value": None}, {"color": "yellow", "value": 0.75}, {"color": "red", "value": 0.9}]}}]},
             ]},
             "options": {"showHeader": True, "cellHeight": "sm"}}
    b.add(table, 24, 22)
    b.add(stat("Scrape targets", [('min by (job) (up)', "{{job}}")], mappings=UPDOWN, color_mode="background", text_mode="value_and_name",
               thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}]), 24, 8)
    return b


def unpackerr_board():
    b = Board("app-unpackerr", "Unpackerr", "Extracts RAR'd torrent downloads so Sonarr and Radarr can import them.")
    g = lambda name: f'sum(unpackerr_gauges{{name="{name}"}})'
    pod = 'namespace="media-v2",pod=~"unpackerr-.*"'
    blue = [{"color": "blue", "value": None}]
    b.row("Now")
    b.add(stat("Scrape", [('max(up{job="media-v2/unpackerr"})', "")], mappings=UPDOWN,
               thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}], color_mode="background"), 3, 4)
    b.add(stat("Uptime", [('max(unpackerr_uptime_seconds_total)', "")], unit="s", thresholds=blue,
               desc="Resets on every pod restart; a restart abandons the extraction in progress"), 3, 4)
    b.add(stat("Extracting", [(g("extracting"), "")], thresholds=blue), 3, 4)
    b.add(stat("Queued", [(g("queued"), "")], thresholds=blue, desc="Archives found and waiting for their turn"), 3, 4)
    b.add(stat("Extracted, awaiting import", [(g("extracted"), "")], thresholds=blue), 3, 4)
    b.add(stat("Imported", [(g("imported"), "")], thresholds=blue, desc="Imported by the arr; extracted copy is deleted after the delete delay"), 3, 4)
    b.add(stat("Failed", [(g("failed"), "")], thresholds=RED_GT0, color_mode="background"), 3, 4)
    b.add(stat("Waiting (nothing to extract)", [(g("waiting"), "")], thresholds=blue,
               desc="Completed downloads in the arr queues with no archive in them"), 3, 4)
    b.row("Extraction")
    b.add(stat("Finished 24h", [('sum(increase(unpackerr_counters{name="finished"}[24h]))', "")], decimals=0, thresholds=blue), 4, 4)
    b.add(stat("Retries 24h", [('sum(increase(unpackerr_counters{name="retries"}[24h]))', "")], decimals=0, thresholds=YEL_GT0), 4, 4)
    b.add(stat("Written 24h", [('sum(increase(unpackerr_bytes_written_total[24h]))', "")], unit="bytes", thresholds=blue), 4, 4)
    b.add(stat("Archives read 24h", [('sum(increase(unpackerr_archives_read_total[24h]))', "")], decimals=0, thresholds=blue), 4, 4)
    b.add(stat("Avg extraction time 24h", [('sum(increase(unpackerr_extract_time_seconds_sum[24h])) / sum(increase(unpackerr_extract_time_seconds_count[24h]))', "")],
               unit="s", thresholds=blue), 4, 4)
    b.add(stat("Media pool free", [('min(sonarr_rootfolder_freespace_bytes)', "")], unit="bytes",
               thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 100e9}, {"color": "green", "value": 500e9}],
               desc="Each extraction is a second copy until the torrent is removed"), 4, 4)
    b.add(ts("Queue state", [('sum by (name) (unpackerr_gauges{name!="waiting"})', "{{name}}")], stack=True), 12, 8)
    b.add(ts("Extraction write rate", [('sum by (app) (rate(unpackerr_bytes_written_total[5m]))', "{{app}}")], unit="Bps"), 12, 8)
    b.row("Sonarr / Radarr queues")
    b.add(ts("Items in arr queue", [('sum by (app) (unpackerr_app_queue_size)', "{{app}}")]), 8, 8)
    b.add(ts("Queue fetch time", [('sum by (app) (rate(unpackerr_app_queue_fetch_time_seconds[10m])) / sum by (app) (rate(unpackerr_app_queue_fetch_total[10m]))', "{{app}}")],
             unit="s"), 8, 8)
    b.add(ts("Queue fetch errors", [('sum by (app) (increase(unpackerr_app_queue_fetch_errors_total[10m]))', "{{app}}")]), 8, 8)
    b.row("Resources")
    b.add(ts("CPU", [(f'sum(rate(container_cpu_usage_seconds_total{{{pod},container="unpackerr"}}[5m]))', "used"),
                     (f'sum(kube_pod_container_resource_requests{{{pod},resource="cpu"}})', "request")], unit="short", desc="Cores; no limit is set"), 8, 8)
    b.add(ts("Memory (working set)", [(f'sum(container_memory_working_set_bytes{{{pod},container="unpackerr"}})', "used"),
                                      (f'sum(kube_pod_container_resource_limits{{{pod},resource="memory"}})', "limit")], unit="bytes"), 8, 8)
    b.add(stat("Restarts 24h", [(f'sum(increase(kube_pod_container_status_restarts_total{{{pod}}}[24h])) or vector(0)', "")],
               thresholds=YEL_GT0, decimals=0), 4, 4)
    b.add(stat("OOMKilled (last exit)", [(f'sum(kube_pod_container_status_last_terminated_reason{{{pod},reason="OOMKilled"}}) or vector(0)', "")],
               thresholds=RED_GT0), 4, 4)
    b.uses_logs = True
    sf = '_stream:{kubernetes.pod_namespace="media-v2"} kubernetes.pod_name:~"^unpackerr-"'
    b.row("Logs (VictoriaLogs)")
    b.add({"type": "logs", "title": "Extraction events", "datasource": LOGS,
           "targets": [ltgt(f'{sf} ("Extraction" OR "Imported" OR "Deleted" OR i(error)) | sort by (_time) desc | limit 200', "range")],
           "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending", "enableLogDetails": True}}, 24, 10)
    return b


# ---------------------------------------------------------------- the stacks
STACKS = [
    # (folder, file, builder)
    ("Homelab", "Homelab/overview.json", overview_board),
    ("Status", "Status/gatus.json", gatus_board),
    ("Authentik", "Authentik/authentik-health.json", lambda: app(
        "app-authentik", "Authentik", "SSO server, worker, outposts and its CNPG cluster.",
        "authentik", gatus="Authentik", traefik="authentik-.*", extras=chain(x_authentik, x_cnpg("authentik-postgres")))),
    ("Immich", "Immich/immich.json", lambda: app(
        "app-immich", "Immich", "Photos server, machine learning, valkey and CNPG postgres.",
        "immich", gatus="Immich", traefik="immich-.*", extras=chain(x_immich, x_cnpg("immich-postgres")))),
    ("MediaApps", "MediaApps/jellyfin.json", lambda: app(
        "app-jellyfin", "Jellyfin", "Jellyfin server and its Oracle jumphost tunnel. GPU transcode detail lives in NVIDIA.",
        "jellyfin|jellyfin-tunnel", gatus="Jellyfin", traefik="jellyfin-.*")),
    ("MediaApps", "MediaApps/media-automation.json", lambda: app(
        "app-media-v2", "Media automation (*arr + SABnzbd)", "Sonarr, Radarr, Prowlarr, Bazarr, Jellyseerr and SABnzbd behind Gluetun.",
        "media-v2", gatus="Sonarr|Radarr|Prowlarr|Bazarr|SABnzbd|Jellyseerr", traefik="media-v2-.*", extras=chain(x_sabnzbd, x_arr))),
    ("MediaApps", "MediaApps/unpackerr.json", unpackerr_board),
    ("MediaApps", "MediaApps/maintainerr.json", lambda: app(
        "app-maintainerr", "Maintainerr", "Library cleanup rules.", "maintainerr")),
    ("MediaApps", "MediaApps/tracearr.json", lambda: app(
        "app-tracearr", "Tracearr", "Jellyfin playback tracking.", "tracearr")),
    ("Voice Assistant", "VoiceAssistant/voice-pipeline.json", lambda: app(
        "app-voice", "Voice pipeline", "Wyoming Piper (TTS), Whisper and speech-to-phrase (STT), Ollama.",
        "piper|whisper|speech-to-phrase|ollama")),
    ("Cameras", "Cameras/frigate.json", lambda: app(
        "app-frigate", "Frigate", "NVR plus the camera discovery job.", "frigate|cameras", traefik="frigate-.*", extras=x_frigate)),
    ("Apps", "Apps/actualbudget.json", lambda: app(
        "app-actualbudget", "Actual Budget", "Budgeting app.", "actualbudget")),
    ("Apps", "Apps/mealie.json", lambda: app(
        "app-mealie", "Mealie", "Recipes.", "mealie", gatus="Mealie", traefik="mealie-.*")),
    ("Apps", "Apps/cms.json", lambda: app(
        "app-cms", "Family sites CMS", "Payload CMS at cms.asandov.com and its CNPG cluster.",
        "cms", gatus="Family Sites CMS", traefik="cms-.*", extras=x_cnpg("cms-postgres"))),
    ("Network", "Network/cloudflare-tunnels.json", lambda: app(
        "app-cloudflare-tunnels", "Cloudflare tunnels", "Tunnel ingress controller, its cloudflared connector and the remote tunnel. Public apps reach the cluster this way.",
        "cloudflare-tunnel-ingress-controller|cloudflare-tunnel-remote", extras=x_cloudflared)),
    ("Network", "Network/twingate.json", lambda: app(
        "app-twingate", "Twingate", "Twingate connectors.", "twingate")),
    ("Network", "Network/unifi.json", lambda: app(
        "app-unifi", "UniFi controller", "UniFi Network application.", "unifi", traefik="unifi-.*")),
    ("Network", "Network/lb-dns.json", lambda: app(
        "app-lb-dns", "MetalLB + external-dns", "BGP LoadBalancer IPs and Unbound host overrides on OPNsense.",
        "metallb-system|external-dns", extras=x_lb_dns)),
    ("Oracle Cloud", "OracleCloud/jumphosts.json", lambda: app(
        "app-oracle", "Oracle jumphosts", "jelly, monero, signal and snowflake VPSes; their node-exporter forwarders and CrowdSec LAPI tunnels.",
        "oracle-telemetry|crowdsec-lapi-tunnel", gatus="CrowdSec LAPI \\\\(.*jumphost\\\\)|CrowdSec LAPI \\\\(signal proxy\\\\)|Signal TLS proxy",
        extras=x_oracle)),
    ("Volunteer", "Volunteer/archiveteam-warrior.json", lambda: app(
        "app-archiveteam", "ArchiveTeam Warrior", "usgovernment, telegram and urlteam2 warriors.",
        "archiveteam-warrior", traefik="archiveteam-warrior-.*")),
    ("Volunteer", "Volunteer/ripe-atlas.json", lambda: app(
        "app-ripe-atlas", "RIPE Atlas probe", "Software probe.", "ripe-atlas")),
    ("Storage", "Storage/garage.json", lambda: app(
        "app-garage", "Garage S3", "Garage object storage (Looped audio in flight).", "garage", extras=x_garage)),
    ("Storage", "Storage/backups.json", lambda: app(
        "app-backups", "Backups (VolSync + CNPG)", "VolSync restic replication to B2 and the CloudNativePG operator and clusters.",
        "volsync-system|cnpg-system", extras=x_volsync)),
    ("KubeVirt", "KubeVirt/virtual-machines.json", lambda: app(
        "app-kubevirt", "KubeVirt", "VMs (Home Assistant, T-Pot hive) and the KubeVirt/CDI control plane.",
        "kubevirt|cdi|kubevirt-manager|home-assistant|tpot", traefik="home-assistant-.*|tpot-.*", extras=chain(x_kubevirt, x_vmi))),
    ("Security", "Security/falco.json", lambda: app(
        "app-falco", "Falco", "Runtime security: rule matches, drops and sensor health.", "falco", extras=x_falco)),
    ("Platform", "Platform/controllers.json", lambda: app(
        "app-platform", "Platform controllers", "Cluster add-ons without their own dashboard: OpenEBS ZFS, snapshots, Multus, NVIDIA device plugin and kube-system.",
        "openebs-zfs|kube-system|nvidia-device-plugin")),
]


def prune(board, check_only):
    """Drop panels whose queries all return nothing; report them."""
    empty, keep = [], []
    for p in board.panels:
        if p["type"] == "row":
            keep.append(p)
            continue
        exprs = [t["expr"] for t in p.get("targets", [])]
        is_logs = p.get("datasource", {}).get("type", "").startswith("victoriametrics-logs")
        ok = any((vl_has_data(e) if is_logs else vm_has_data(e)) for e in exprs)
        if not ok and not any(s in " ".join(exprs) for s in SPARSE):
            empty.append(p["title"])
            if not check_only:
                continue
        keep.append(p)
    # remove rows left with no panels under them
    out = []
    for i, p in enumerate(keep):
        if p["type"] == "row" and (i + 1 == len(keep) or keep[i + 1]["type"] == "row"):
            continue
        out.append(p)
    board.panels = out
    return empty


def relayout(board):
    """Recompute gridPos after pruning so there are no holes."""
    y = x = row_h = 0
    for p in board.panels:
        w, h = p["gridPos"]["w"], p["gridPos"]["h"]
        if p["type"] == "row":
            if x:
                y += row_h
            x, row_h = 0, 0
            p["gridPos"] = {"x": 0, "y": y, "w": 24, "h": 1}
            y += 1
            continue
        if x + w > 24:
            y += row_h
            x, row_h = 0, 0
        p["gridPos"] = {"x": x, "y": y, "w": w, "h": h}
        x += w
        row_h = max(row_h, h)


def main():
    check = "--check" in sys.argv
    for folder, path, build in STACKS:
        b = build()
        empty = prune(b, check)
        relayout(b)
        print(f"{path:45s} panels={sum(p['type'] != 'row' for p in b.panels):3d} empty={empty}")
        if not check:
            os.makedirs(os.path.join(HERE, os.path.dirname(path)), exist_ok=True)
            with open(os.path.join(HERE, path), "w") as f:
                json.dump(b.json(), f, indent=2)
                f.write("\n")


if __name__ == "__main__":
    main()
