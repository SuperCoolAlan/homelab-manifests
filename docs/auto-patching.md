# Auto-patching

Goal: a fix for a newly published CVE is running in the cluster in under 24 hours, without anyone merging a PR.

## Flow

1. **Sweep.** Renovate runs every 6 hours (00, 06, 12, 18 UTC) and opens a PR per update.
2. **Check.** `validate` renders every kustomization and schema-checks the result ([renovate-ci.md](renovate-ci.md)).
3. **Merge.** A second Renovate run an hour after each sweep merges the PRs that are green and allowed to automerge.
4. **Deploy.** ArgoCD autosync (prune + selfHeal) rolls the merged commit out.

Worst case from release to rollout is about 7 hours: a release published just after a sweep waits 6 hours for the next one, then an hour for the merge pass.

Renovate merges the PRs itself (`platformAutomerge: false`). `main` has no branch protection, which GitHub's own auto-merge needs, and direct pushes to `main` have to keep working.

## What merges without a human

| Update | Most packages | Gated packages | cilium, argo-cd, monerod, p2pool |
|---|---|---|---|
| digest | auto | auto | manual |
| patch | auto | auto | manual |
| minor | auto | manual | manual |
| minor on a 0.x version | manual | manual | manual |
| major | manual | manual | manual |

**Gated packages** are the ones where a bad rollout cuts off the network or login, migrates data one way, or has to move with something else:

- Network and access: metallb, traefik, cert-manager, cloudflared
- Login: authentik
- Databases, backups, object store: cloudnative-pg, volsync, garage
- One-way data migrations: immich (chart and server), jellyfin, unifi
- Coupled sets: greenbone (gsa, gvmd, openvas-scanner), nvidia-device-plugin, frigate, kubectl

They still take patches unattended, because that is where security fixes ship.

**Fully manual:** cilium and argo-cd (if either breaks, a git revert cannot deploy the fix), and monerod and p2pool (a restart reconnects monerod).

The rules live in `packageRules` in `renovate.json5`. Later rules override earlier ones, so the order there matters.

## What the check does not prove

`validate` proves the manifests render and match their schemas. It does not start the app. An update that renders cleanly and then crash-loops will merge and deploy.

## When an update breaks something

1. `git revert <merge commit>` and push to `main`. ArgoCD rolls back.
2. Hold the package until it is fixed upstream, with a comment saying why and when to lift it:

   ```json5
   {
     // <what breaks, and what lifts this>
     matchPackageNames: ['<package>'],
     allowedVersions: '<x.y.z',
   },
   ```

A revert does not undo a database migration. That is why the one-way packages keep minors manual; take a backup before merging those.

## Changing the policy

- **Gate a package:** add it to the gated `matchPackageNames` list (minors manual) and to the patch list below it (patches auto), or to the first list only to make it fully manual.
- **Track a new image:** put `# renovate: datasource=docker depName=<org>/<image>` on the line above its `tag:` or `image:`. Unannotated images are never bumped.
- **Run now:** *Actions → Renovate → Run workflow*.

## Not covered

- **Version caps** in `renovate.json5` (argocd, gvmd, kubectl, python and others): a fix above the cap never arrives.
- **Unannotated images and floating tags** (`latest`, `main`, `stable`): Renovate does not see them.
- **Vendored charts** (authentik, volsync, twingate): CI pushes the re-vendored chart with the workflow token, which starts no new check run, so those PRs have no green check and wait for a manual merge.
- **Everything outside Kubernetes manifests:** Talos, the Kubernetes version, OPNsense, the Oracle hosts, the Home Assistant VM.
- **Measurement:** nothing alerts when a fixable CVE has been open longer than 24 hours.
