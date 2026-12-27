# Greenbone (OpenVAS) network scanner

Vulnerability scans of the LAN, the IoT VLAN, the MetalLB VIPs and the pod network.

| Tasks | When (America/Chicago) | What |
|---|---|---|
| LAN, IoT VLAN, LoadBalancer VIPs | Saturday 01:00 | Full and fast, all IANA TCP ports |
| LAN UDP, IoT VLAN UDP | Sunday 01:00 | Full and fast, 28 common UDP service ports |
| Pod network | Sunday 01:00 | Full and fast on both node pod CIDRs; add a CIDR here when a node joins |
| LAN CVE, IoT VLAN CVE, LoadBalancer VIPs CVE | Daily 05:00 | CVE scanner: no packets, matches software found by the last full scan against new CVEs |

Service ClusterIPs are not scanned: the /12 is past gvmd's 4095-host target limit and each one only fronts pod ports the Pod network task already reaches. Results go to Grafana (Security → Greenbone Network Vulnerabilities) and to Discord through `alertgroup: homelab`.

- **UI:** https://greenbone.local.asandov.com. Log in through Authentik, then as GSA user `admin`. The password is in `secrets/greenbone-admin.enc.yaml`.
- **Chart:** `chart/openvas` is [fpm-git/Greenbone-Community-Edition-Helm](https://github.com/fpm-git/Greenbone-Community-Edition-Helm) 1.2.1 @ `53a43a8`, unmodified. Make every change through `values.yaml` and the patches in `kustomization.yaml`, so a re-vendor stays a plain copy.
- **Scan objects:** the exporter sidecar creates the port lists, schedules, targets, tasks and overrides listed in `exporter/scan.json` when they don't exist. Top-level keys are defaults that a task can override; `target` reuses another task's target. `overrides` are accepted findings, set to severity Log so they leave the dashboard and alerts. It never modifies or deletes them. To change a target's hosts, delete its task and target in GSA, and the exporter recreates them from git within 5 minutes.
- **Admin password:** gvmd only reads `PASSWORD` when it first creates the admin user. To rotate it, run `gvmd --user=admin --new-password=...` in the `gvmd` container, then update the SOPS secret. The exporter logs in with the secret, so the two must match.
- **Feed:** feed data is copied in by init containers when the pod starts. The `openvas-feed-update` CronJob restarts the pod every Thursday at 03:00 to pull new feed images. On first start, loading the VTs and SCAP data takes a few hours, and scans before that give incomplete results.
- **Load:** tasks run at most 4 hosts and 3 checks per host at a time. The scanner runs on ramhaus, whose e1000e NIC can lock up under heavy TX and take the home network down with it, so raise these limits carefully.
