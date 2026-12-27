# CrowdSec

Crowd-sourced intrusion detection and remediation, split across five engines
(LAPIs): this cluster's, and one on each Oracle VPS (monero-jumphost,
jelly-jumphost, snowflake-jumphost and signal-proxy), because their exposure differs. Bans are not shared between
engines; each gets CAPI plus its own Console blocklist subscriptions.

Deployed 2026-08-31 to 2026-09-15. Design and rationale: `docs/crowdsec-plan.md`.
State in this file was checked on 2026-12-27.

## Topology

```
  cluster (ns: crowdsec)                   Oracle VCN 10.67.0.0/24
  ┌──────────────────────────────────┐     ┌─────────────────────────────────────┐
  │ LAPI (crowdsec-lapi) :8080       │     │ monero-jumphost                     │
  │   SQLite on fast-array PVC       │     │   LAPI, agent (sshd), nftables      │
  │   ▲                              │     ├─────────────────────────────────────┤
  │   ├─ log processor               │     │ jelly-jumphost                      │
  │   │  (VictoriaLogs, 5 streams)   │     │   LAPI, agent (caddy + sshd),       │
  │   └─ traefik bouncer plugin      │     │   nftables                          │
  │      enforces on tunnel apps     │     ├─────────────────────────────────────┤
  │                                  │     │ snowflake-jumphost                  │
  │ crowdsec-web-ui ── WG peer pods ─┼────►│   LAPI, agent (sshd), nftables      │
  │   (talos/crowdsec-lapi-tunnel)   │     ├─────────────────────────────────────┤
  └──────────────────────────────────┘     │ signal-proxy                        │
                                           │   LAPI, agent (sshd), nftables      │
                                           └─────────────────────────────────────┘
```

Each Oracle engine is self-contained: its agent and bouncer talk to the LAPI on
the same host. The only CrowdSec traffic that leaves a host is the web UI reading
its LAPI through that host's WireGuard peer pod. Box-level details:
`docs/oracle-wireguard-jumphost.md`.

## What is deployed

| Component | Where | State |
|---|---|---|
| LAPI | this dir, `crowdsec-lapi` Deployment | live, v1.8.2 (chart 0.24.3), enrolled in Console as `talos-ramhaus` |
| Log processor | this dir, `crowdsec-agent` Deployment | live, reads VictoriaLogs (no DaemonSet) |
| monero engine | monero-jumphost, apt `crowdsec` 1.7.8 + `crowdsec-firewall-bouncer-nftables` 0.0.36 (held) | live, Console `oracle-monero-jumphost`, bouncer `cs-firewall-bouncer-monero` |
| jelly engine | jelly-jumphost, same packages (held) | live since 2026-09-14, Console `oracle-jellyfin-jumphost`, bouncer `oracle-fw` |
| snowflake engine | snowflake-jumphost, same packages (held) | live since 2026-09-15, Console `oracle-snowflake-jumphost`, bouncer `cs-firewall-bouncer-1789489309` |
| signal engine | signal-proxy, same packages (held) | live since 2026-09-15, Console `oracle-signal-proxy`, bouncer `cs-firewall-bouncer-1789492027` |
| Traefik bouncer | `cluster-services/traefik` (plugin + Middleware) | live, bouncer `traefik-bouncer` |
| Web UI | this dir, `web-ui.yaml` (crowdsec-web-ui) | `crowdsec.local.asandov.com`, machine `crowdsec-web-ui` on all five LAPIs |
| LAPI tunnel peers | `talos/crowdsec-lapi-tunnel` | WG peers `10.100.0.5` (jelly) / `10.100.0.6` (monero) / `10.100.0.11` (snowflake) / `10.100.0.13` (signal); only path into the Oracle LAPIs |
| AppSec / WAF | — | not deployed |
| Cloudflare Worker bouncer | — | not deployed (see Todo) |
| OPNsense satellite | — | not deployed |

### Detection coverage

| Source | Acquisition | State |
|---|---|---|
| Traefik access logs (all tunnel apps) | `type: traefik` | working: about 20 alerts a month for HTTP probing, admin-interface probing and sensitive files |
| Caddy access logs (jellyfin, photos) | file, jelly engine | working |
| sshd (all four Oracle hosts) | journald, each host's engine | working: 130 to 230 brute-force alerts a week per host |
| Jellyfin | `type: jellyfin` | lines arrive; verified end to end at rollout with a real client IP |
| Immich | `type: immich` | lines arrive; logs the real client IP natively |
| Jellyseerr | `type: jellyseerr` | **broken**: reads no lines, see Known issues |
| Authentik | `type: authentik` | **broken**: reads every line, parses none, see Known issues |
| nginx (signal-proxy) | none | **not acquired**: the `crowdsecurity/nginx` collection is installed but no nginx log is read |

The Jellyfin, Immich and Jellyseerr parsers only match failed-login lines, so
"Parsed: 0" in `cscli metrics` is normal for them between attacks.

### Enforcement

- **Tunnel apps** (auth, jellyseerr, status, crowdsec, mealie, cms): traefik bouncer plugin.
- **jellyfin.asandov.com, photos.asandov.com + VPS sshd**: nftables bouncer on each Oracle VPS,
  fed by that VPS's own LAPI. monero-jumphost's bouncer also drops banned IPs
  on the forwarded monerod P2P path (18080).
- **Home WAN**: nothing — no inbound forwards, default-deny already covers it.

Cluster LAPI decisions come from our own scenarios plus CAPI (community) and
two subscribed blocklists (FireHOL GreenSnow, FireHOL BotScout). About 18.4k are
enforced: roughly 15k from CAPI, 3.4k from the blocklists, and a handful of live
local detections. Each Oracle engine carries about the same, with CAPI's ssh
brute-force list in place of most of the HTTP one. Subscriptions are per engine,
so nothing carries over between the five.

## Operating it

**crowdsec-web-ui** at `crowdsec.local.asandov.com` and `crowdsec.asandov.com`
shows all five engines in one place (authentik forward-auth, then OIDC via
auth.asandov.com; "ArgoCD Admins" get admin). The public host's forward-auth
comes from the authentik-managed `public-proxy` outpost (provider
`crowdsec-public`, deployment `ak-outpost-public-proxy`, not in git) because
the embedded outpost redirects browsers to auth.local.asandov.com. It
reaches the Oracle LAPIs through `talos/crowdsec-lapi-tunnel`: one WireGuard
peer pod per VPS, a NetworkPolicy that admits only the web-ui pod, and a VPS
INPUT rule that accepts 8080 only from that peer. The Oracle LAPIs listen on
`0.0.0.0:8080`; the host firewall and the OCI security list (no 8080 rule) are
what keep them off the internet. Alert deletion from the UI is intentionally
unavailable (no `trusted_ips` entry); decisions work.

Visibility also comes from:

- **Grafana** → Security → CrowdSec Overview (ServiceMonitors feed VM).
- **Console** at app.crowdsec.net — alerts with geo/AS enrichment.
- **cscli** in the LAPI pod, e.g.
  `kubectl exec -n crowdsec deploy/crowdsec-lapi -- cscli alerts list`

`crowdsec-lapi.local.asandov.com` is the LAPI **API**, not a UI. It exists so
remote satellites can register.

### Lockout recovery

If a ban ever catches your own IP, it only affects the Oracle VPSes or the
tunnel apps — never cluster access, which is Twingate → LAN and touches
neither. Delete it on the engine that issued it:

```
kubectl exec -n crowdsec deploy/crowdsec-lapi -- cscli decisions delete --ip <ip>   # tunnel apps
ssh oracle-monero-jumphost sudo cscli decisions delete --ip <ip>
ssh oracle-jellyfin-jumphost sudo cscli decisions delete --ip <ip>
ssh oracle-snowflake-jumphost sudo cscli decisions delete --ip <ip>
ssh oracle-signal-proxy sudo cscli decisions delete --ip <ip>
```

Bouncers pick that up within their poll interval (~60s), no git round-trip. If
a ban blocks SSH to a VPS, use the OCI Console's instance console connection on
that VPS (or SSH from another one over the VCN).

A `trusted-admin` allowlist in each LAPI's database is the guard against this.
Admin IPs are never committed to git, so the lists are kept by hand, and today
only the cluster's has anything in it:

| Engine | `trusted-admin` |
|---|---|
| cluster | 1 entry |
| jelly, monero | exists, empty |
| snowflake, signal | not created |

Until the Oracle lists are filled, nothing stops a host from banning the home IP,
and a ban on jelly-jumphost also drops its WireGuard tunnel. The jelly engine
carries one parser whitelist for the known trigger:
`/etc/crowdsec/parsers/s02-enrich/immich-thumbnail-404-whitelist.yaml` drops the
404 bursts the Immich apps make on thumbnails of deleted assets, which otherwise
trip `http-probing`.

Home egress is a Cox DHCP address and can change on lease loss or a modem
swap; re-add it on **every** engine when it changes:
`cscli allowlists create trusted-admin -d "admin egress"` once, then
`cscli allowlists add trusted-admin <ip> -d "home"`.

### Testing a bouncer without banning yourself

Replay an IP through traefik from inside the pod network (trusted for XFF),
rather than banning your own address:

```
kubectl exec -n crowdsec deploy/crowdsec-lapi -- wget -qS -O /dev/null \
  --header="Host: status.asandov.com" --header="X-Forwarded-For: <banned-ip>" \
  http://traefik.traefik.svc.cluster.local:8081/
```

Banned → 403, clean → 200.

## Gotchas that cost us time

- **LAPI secrets must stay SOPS-pinned.** Kustomize re-renders the chart on
  every sync, so chart-generated random secrets would churn and break agent
  auth. Never drop `secrets.externalSecret`.
- **Acquisition `labels.type` must equal the hub parser's `program` filter**
  exactly. Check the parser source, don't guess.
- **VictoriaLogs tail mode starts at "now"** — no replay across processor
  restarts, and crowdsec#3653 means the processor exits if VL is unreachable
  past `max_failure_duration` (raised to 10m here).
- **The Oracle packages are apt-held at 1.7.8** (`crowdsec`, and the bouncer at
  0.0.36), so unattended-upgrades skips them. See Todo before relying on that.
- **The traefik bouncer must keep `updateMaxFailure: -1`.** With the default it
  returns 403 for every tunnel app while the LAPI restarts.
- **New VMServiceScrapes need a vmagent restart** — its Role can't hot-reload
  and the CR status lies about it.
- **`cscli bouncers delete <name>` also deletes every `<name>@<ip>` row**, which
  revokes the key for the live bouncer too. Delete stale `@ip` rows by full name.

## Known issues

### Authentik detection is broken

`firix/authentik-logs`: thousands of hits, zero parsed. Two independent causes:

1. The parser expects the whole JSON in the log line
   (`JsonExtract(evt.Parsed.message, 'action')`), but the VictoriaLogs
   collector **flattens** JSON — `action`, `client_ip` and `identifier` become
   separate VL fields and CrowdSec only receives the short `_msg`
   (`"invalid_login"`). A LogsQL `format` pipe rebuilds the JSON correctly in
   query mode but **tail mode rejects it with a 500**, and tail is what the
   datasource uses.
2. Authentik records `client_ip` as the **cloudflared pod IP**, not the real
   client, so even with parsing fixed the private-range whitelist would
   discard every event. Routing was ruled out — only one `cloudflare-tunnel`
   Ingress exists and it points at traefik. This is Authentik's own
   X-Forwarded-For handling; note its default trusted CIDRs already include
   `10.0.0.0/8`, so the obvious setting is not the answer.

Best path is probably to skip VictoriaLogs for Authentik entirely: Authentik
webhook notification transport → CrowdSec `http` datasource, which carries
the real IP and structured fields directly.

### Jellyseerr detection reads nothing

The acquisition query selects pods labelled `app.kubernetes.io/name: jellyseerr`.
Since the move to the Seerr chart the pods carry `name: seerr-chart` and
`instance: jellyseerr`, so the query matches no logs (the `instance` label matches
about 110k lines a week). Selecting on `instance` fixes the feed. Whether the
`LePresidente/jellyseerr` parser still matches Seerr's failed-login lines is
untested. Seerr authenticates against Jellyfin, so the jellyfin scenarios cover
most of that surface meanwhile.

## Todo / investigate later

- [ ] **Fix Authentik detection** (above). Highest-value gap — Authentik is the
      front door to everything.
- [ ] **Fix the Jellyseerr acquisition query** (above), then test a failed login.
- [ ] **Fill `trusted-admin` on the four Oracle engines** (see Lockout recovery).
- [ ] **Lift the apt holds on the Oracle hosts.** They were set to keep agents at
      or below a central LAPI's version. Each host now runs its own LAPI, so the
      holds only keep security updates out; the cluster is already on 1.8.2.
- [ ] **Acquire nginx logs on signal-proxy**, or remove the unused collection.
- [ ] **AppSec / WAF.** Unlocked because traefik sits in the request path;
      the bouncer plugin already speaks it (`crowdsecAppsecEnabled`). Blocks
      individual malicious requests (SQLi/XSS, CVE virtual patching) rather
      than just patterns.
- [ ] **Notifications.** CrowdSec notification plugins → the existing
      Alertmanager, so attacks surface without going and looking.
- [ ] **Cloudflare Worker bouncer.** Largely redundant since the traefik
      plugin blocks the same traffic at origin; only adds edge bandwidth
      savings. Decided config if revisited: free plan, hard ban,
      `only_include_decisions_from: ["crowdsec","cscli"]` (blocklists would
      blow the 1k/day KV write quota). Needs a Cloudflare **user** API token.
- [ ] **OPNsense satellite.** Low value with no inbound forwards — visibility
      and shared telemetry only.
- [ ] **Audit other JSON-logging apps** for the flattening problem in
      "Known issues" — any app whose JSON message key is not in the
      collector's `msgField` list is silently invisible to both VL search and
      CrowdSec.

The LAPI database is 24 MB on a 1Gi PVC at ~18k decisions, so storage is not a
concern at this size.
