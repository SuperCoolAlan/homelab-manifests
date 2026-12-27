# CrowdSec: design and rollout

Rolled out 2026-08-31 to 2026-09-15. This records what was built, how it differs from the original plan, and why. Day-to-day operation, gotchas and the todo list are in [`talos/cluster-services/crowdsec/README.md`](../talos/cluster-services/crowdsec/README.md).

State below was checked on 2026-12-27.

## What is exposed

| Surface | Path | Real client IP | Blocked by |
|---|---|---|---|
| Tunnel apps: auth, jellyseerr, status, crowdsec, mealie, cms | Cloudflare Tunnel → traefik `tunnel` entrypoint → app | `X-Forwarded-For` from cloudflared | traefik bouncer plugin |
| jellyfin.asandov.com, photos.asandov.com | jelly-jumphost Caddy → WireGuard → cluster | at Caddy | nftables bouncer on the host |
| sshd on the four Oracle hosts | direct | yes | nftables bouncer on each host |
| monerod P2P (18080) | monero-jumphost forward | yes | nftables bouncer on the host |
| Home WAN (OPNsense) | no inbound forwards | n/a | nothing; default-deny covers it |

The Oracle hosts are the only things on the internet without Cloudflare in front, so they see the most hostile traffic: each raises 130 to 230 ssh brute-force alerts a week, against about 20 a month for the tunnel apps.

## How CrowdSec fits

Log processors parse logs and raise alerts. A LAPI stores the resulting ban decisions, plus the community blocklist (CAPI) and any Console blocklists the engine subscribes to. Bouncers enforce the LAPI's decisions wherever traffic can be dropped.

## Architecture as built

Five independent engines, each with its own LAPI, Console enrollment and bouncer. Bans are not shared between them.

| Engine | Version | Reads | Enforces with | Decisions |
|---|---|---|---|---|
| cluster (`crowdsec` namespace) | 1.8.2, chart 0.24.3 | VictoriaLogs: traefik, jellyfin, immich, authentik, jellyseerr | traefik plugin v1.7.1 | ~18.4k |
| jelly-jumphost | 1.7.8 (apt, held) | Caddy access log, sshd | nftables bouncer 0.0.36 | ~18.5k |
| monero-jumphost | 1.7.8 (apt, held) | sshd | nftables bouncer 0.0.36 | ~18.4k |
| snowflake-jumphost | 1.7.8 (apt, held) | sshd | nftables bouncer 0.0.36 | ~18.4k |
| signal-proxy | 1.7.8 (apt, held) | sshd | nftables bouncer 0.0.36 | ~18.4k |

Nearly all decisions are pre-emptive: about 15k from CAPI and 3.4k from two Console blocklists (FireHOL GreenSnow, FireHOL BotScout). Local detections are a handful at any time.

`crowdsec-web-ui` shows all five engines in one place. It reaches the Oracle LAPIs through `talos/crowdsec-lapi-tunnel`, one WireGuard peer pod per host.

## Where the build departed from the plan

| Planned | Built | Why |
|---|---|---|
| One central LAPI in the cluster; Oracle hosts as agents and bouncers over WireGuard | One engine per Oracle host | Exposure differs per host, and a host must keep blocking when the tunnel or the cluster is down. |
| Detection-only first, bouncers later | Bouncers live the same day | Alerts carried real client IPs from the first tests, and a decision nothing enforces is only a log line. |
| Cloudflare Worker bouncer at the edge for tunnel apps | Tunnel traffic routed through traefik, bouncer plugin at the origin | The free Workers plan allows 1,000 KV writes a day, which the blocklists exceed. Routing through traefik also puts a proxy in the path for AppSec later. |
| Agent version pinned to the central LAPI's | Hosts still held at 1.7.8 | The pin predates the split. Each host now has its own LAPI, so the reason is gone; see the README todo. |
| OPNsense satellite | Not built | No inbound forwards, so it would add visibility only. |

Two choices that should not be undone without a reason:

- **The traefik bouncer keeps serving when the LAPI is unreachable** (`streamStartupBlock: false`, `updateMaxFailure: -1`). It enforces its cached decisions and lets everything else through. Failing closed returns 403 on every tunnel app whenever the LAPI restarts.
- **Admin IPs never go in git.** Lockout protection is the `trusted-admin` allowlist in each LAPI's database, kept by hand.

## What it does not cover

- **Authentik logins.** The parser sees every line and parses none; details in the README. This is the largest gap, because Authentik is the front door to most apps.
- **Individual malicious requests.** Without AppSec, a single exploit attempt from a clean IP gets through; bans follow patterns, not payloads.
- **Egress and lateral movement.** CrowdSec is an inbound tool.
- **The LAN and the pod network.** Nothing reads those logs.
