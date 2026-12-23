# Monitoring

This stack provides host monitoring and alerting with a push architecture.
Central Prometheus, Alertmanager, and Grafana run on `internal-docker`.
Monitored hosts run Grafana Alloy as a systemd agent; Alloy scrapes the local
`node_exporter` and its own metrics, tags every series with inventory labels,
and pushes them over the private NetBird overlay to a Caddy receiver on
`internal-docker`.

## Architecture

- **Prometheus** (`prom/prometheus:v3.17.0`) receives remote-write samples at
  `/api/v1/write` (`--web.enable-remote-write-receiver`). It also scrapes
  itself and Alertmanager, and publishes only on `127.0.0.1:9090` on
  `internal-docker`. It uses a private bridge network (`172.31.250.0/29` by
  default) and persistent named volumes. TSDB configuration retains 30 days
  and caps storage at 10GB by default (`monitoring_prometheus_retention` and
  `monitoring_prometheus_retention_size`), with a default 20m out-of-order
  acceptance window (`monitoring_prometheus_out_of_order_time_window`). The
  10GB cap is a starting value to tune against free capacity on
  `internal-docker`; keep expected TSDB growth plus other host data within the
  80-85% sizing guidance.
- **Caddy receiver** reuses the existing Caddy instance on `internal-docker`.
  A site block for `monitoring_remote_write_domain` (default
  `monitoring.overlay.<home_domain>`) gets a certificate through the existing
  Cloudflare DNS-01 `tls` pattern. Only an exact `POST /api/v1/write` request
  with basic auth (`monitoring_remote_write_username`, default `prometheus`,
  and the bcrypt hash from `vault_monitoring.remote_write_password_hash`) is
  proxied to `127.0.0.1:<monitoring_prometheus_port>`; every other path or
  method receives `respond 404`. No public DNS record or new public listener
  is added, and the Prometheus container port stays loopback-published.
- **Alertmanager** (`prom/alertmanager:v0.35.1`, clustering disabled) sends
  email through an external SMTP server. Prometheus-native rules live in
  `ansible/roles/monitoring/files/rules/`; host absence rules are generated
  from inventory on every deploy (`ansible/roles/monitoring/templates/absence-rules.yml.j2`).
  Pair-specific filesystem and memory warning/critical inhibition is preserved.
  `HostTelemetryMissing` inhibits other host alerts for the same `host` label,
  but does not inhibit itself.
- **Grafana** (`grafana/grafana:13.4.1`) only displays dashboards; it is not in
  the alert delivery path. It is provisioned with the Prometheus datasource and
  read-only dashboards from `ansible/roles/monitoring/files/dashboards/`.
  `GF_SECURITY_SECRET_KEY` comes from required
  `vault_monitoring.grafana_secret_key` through the root-only `grafana-env`
  file. Sign-up and anonymous access are disabled.
- **Host agents** use the `monitoring_agent` role (with `node_exporter`
  imported before it) in the monitoring agent play in `ansible/main.yml`.
  The play selects NetBird overlay peers positively, mirroring
  `overlay_networking.yml`: `proxmox_all_qemu` hosts tagged
  `role_zone_private` or `role_zone_public` (excluding `role_netbird` and
  `role_infrastructure_bootstrap`), `internal-docker`, and `hcloud` hosts
  (excluding `role_netbird`). This covers the monitored peer hosts including
  `internal-docker`, `dns01`/`dns02`, home and public VMs, and Hetzner hosts.
  The same positive selection (also excluding `vyos` and `localhost`) drives
  absence-rule generation; there is no separate expected-host list to
  maintain.
  - Alloy is pinned to `1.23.0` with verified amd64/arm64 release SHA-256
    checksums, installed under `/usr/local/lib/alloy-1.23.0` and linked at
    `/usr/local/bin/alloy`.
  - It runs as the unprivileged `alloy` user/group with a hardened systemd
    unit (`NoNewPrivileges`, `ProtectSystem=strict`, `ProtectHome`,
    `PrivateTmp`, `CapabilityBoundingSet=`, `RestrictAddressFamilies`,
    `ReadWritePaths=/var/lib/alloy`, and related protections).
  - The config at `/etc/alloy/config.alloy` (root:alloy `0640`) scrapes
    `127.0.0.1:9100` as `job="node"` and `127.0.0.1:12345` (Alloy self) as
    `job="alloy"`, forwarding both to `prometheus.remote_write` at
    `https://monitoring.overlay.<home_domain>/api/v1/write`. Basic auth reads
    the password from `/etc/alloy/remote_write_password` (alloy:alloy `0600`),
    and TLS verification is never skipped. Every series, including generated
    `up`, carries `host=<inventory_hostname>`, `instance=<inventory_hostname>`,
    `job`, `role` from `role_*` inventory groups, and optional `zone` from
    `role_zone_*` groups.
  - Alloy's persistent WAL lives at `/var/lib/alloy`; `prometheus.remote_write`
    WAL cleanup keeps about the last 15 minutes (truncate 5m, min keepalive
    5m, max keepalive 15m).
  - Alloy exposes its own HTTP listener only on `127.0.0.1:12345`.
- **node_exporter** (`1.13.1`) is installed by `ansible/roles/node_exporter/`
  in the monitoring agent play in `ansible/main.yml`, sharing the same positive
  NetBird overlay-peer host selection as Alloy, and binds only to
  `127.0.0.1:9100`. It keeps the useful default collectors, allowlisted
  systemd collector, textfile directory
  `/var/lib/node_exporter/textfile_collector`, filesystem filtering
  that preserves real filesystems including `/mnt` SMB mounts, and netdev
  filtering that drops loopback/container interfaces while keeping physical,
  bond, VLAN, and tunnel/uplink devices. No host firewall rules open port 9100.

## Private NetBird DNS setup

The receiver name is private and distributed by NetBird Custom DNS Zones. No
Cloudflare/public DNS record is created for it.

NetBird DNS management is enabled on `internal-docker` and `dns01`/`dns02`
(`netbird_peer_disable_dns: false`); other monitored peers already default to
DNS management enabled. The `netbird_peer` role records the applied
`--disable-dns` value and disconnects/reconnects with `netbird up` when that
value changes, because `netbird up` ignores flags on an already-connected
daemon.

Before or during first deployment, configure the zone in the NetBird dashboard
under **Networking > DNS > Zones**:

1. Create a zone such as `overlay.<home_domain>` (for example
   `overlay.example.com`). Enable the zone and assign distribution
   groups containing the monitored peers (including `internal-docker` and all
   agent hosts). Search-domain expansion is optional; full names work without
   it.
2. Add an IPv4 `A` record `monitoring.overlay.<home_domain>` pointing at
   `internal-docker`'s reserved NetBird overlay IPv4 address (the
   `100.64.0.0/10` address shown for the peer in NetBird; confirm with
   `netbird status` on `internal-docker`).
3. Confirm monitored peers can resolve the receiver name before relying on
   remote write, and that `internal-docker`'s firewall/Caddy can be reached over
   the NetBird overlay on HTTPS.

`monitoring_remote_write_domain` and `monitoring_remote_write_username` can be
overridden in `ansible/group_vars/all/monitoring.yml` if the operator chooses a
different private name or username; keep the record in the same private zone.

## Required vault values (pre-merge)

Add a **new** `vault_monitoring` structure to the encrypted
`ansible/group_vars/all/vault` before merging this PR. The deploy workflow runs
on pushes to `main`, and the monitoring roles intentionally fail until these
values exist. Do not reuse Vaultwarden credentials and do not commit plaintext
secrets.

```yaml
vault_monitoring:
  alert_recipient: "ops@example.com"
  smtp:
    host: "smtp.example.com"
    port: 587
    from: "monitoring@example.com"
    username: "monitoring@example.com"
    password: "<user-provided SMTP password>"
  grafana_admin_password: "<user-provided Grafana admin password>"
  grafana_secret_key: "<random stable Grafana secret key>"
  remote_write_password: "<shared plaintext password for Alloy agents>"
  remote_write_password_hash: "$2a$14$...<bcrypt hash generated from remote_write_password>"
```

- Generate `grafana_secret_key` once (for example with
  `openssl rand -hex 32`) and keep it stable across restarts and deployments;
  Grafana uses it for signing and envelope encryption. Changing it after
  Grafana has stored secrets can make those secrets unreadable, so rotate it
  only with a re-encryption or reset procedure, such as re-entering stored
  secure settings or restoring from a backup.
- Generate the shared agent password once, then produce the Caddy hash from
  that same plaintext (for example with `caddy hash-password`, or inside the
  pinned Caddy image). Store the plaintext in `remote_write_password` and the
  bcrypt string (`$2a$...`/`$2b$...`/`$2y$...`) in
  `remote_write_password_hash`. The monitoring role validates that both are
  non-empty and that the hash looks like bcrypt, and never logs these values.
- The remote-write password is shared by all agents and trusted to submit
  series with any `host` label. A compromised agent host can read its own
  password file, forge another host's telemetry, or suppress absence alerts,
  so the receiver must remain private to the NetBird overlay and never be
  exposed publicly. To rotate the shared password, update both
  `vault_monitoring.remote_write_password` and
  `vault_monitoring.remote_write_password_hash`, then rerun the playbook to
  roll the agents and central Caddy/Prometheus containers.
- `monitoring_alertmanager_smtp.require_tls` defaults to `true`; if the SMTP
  provider requires implicit TLS (for example port 465), set
  `monitoring_alertmanager_smtp.force_implicit_tls: true` in
  `ansible/group_vars/all/monitoring.yml`.

## Alerts and absence rules

- `NodeExporterDown` (`up{job="node"} == 0`) and `AlloySelfScrapeFailed`
  (`up{job="alloy"} == 0`) detect host-agent scrape failures in the pushed
  series.
- The monitoring role renders one `prometheus/rules/absence-rules.yml` file
  from the current Ansible inventory on every deploy. For each monitored host
  (the same selection as the agent play) it creates a `HostTelemetryMissing`
  rule using an exact host matcher:
  `absent_over_time(up{job="alloy",host="<host>"}[3m]) == 1`, with `for: 2m`,
  severity `critical`, a `host` label, and annotations naming the host.
  `monitoring_absence_window` and `monitoring_absence_for` are role defaults.
  Removing a host from inventory removes its rule on the next deploy; no manual
  rule list is needed. A host that has never reported alerts after the `for`
  duration, a stopped host alerts after the lookback plus `for`, and recovery
  resolves the alert.
- `HostTelemetryMissing` inhibits other host alerts on the same `host`, while
  avoiding self-inhibition and cross-host inhibition.

## Deployment and validation

Deploy with the normal playbook after adding the vault values and NetBird DNS
zone record:

```sh
cd ansible
ansible-playbook --syntax-check main.yml
ansible-playbook main.yml --ask-vault-pass
```

Native monitoring tools (`promtool` 3.17.0, `amtool` 0.35.1, and `alloy`
1.23.0) can be run manually where useful:

```sh
promtool check config <rendered-prometheus.yml>
promtool test rules ansible/tests/monitoring/rules_test.yml
amtool check-config <rendered-alertmanager.yml>
alloy validate <rendered-config.alloy>
```

`ansible/tests/monitoring/rules_test.yml` is kept as a native `promtool test
rules` asset. CI runs the normal lint and Ansible syntax-check jobs (for
example `ansible-playbook --syntax-check main.yml`); monitoring configuration
is verified during deployment.

## Access and dashboards

- Grafana: `https://grafana.<local_domain>`, user `admin` (configurable with
  `monitoring_grafana_admin_user`) and the password from
  `vault_monitoring.grafana_admin_password`. Provisioned dashboards are
  read-only.
- Prometheus: `ssh -L 9090:127.0.0.1:9090 <admin>@internal-docker`, then open
  `http://127.0.0.1:9090`.
- Alertmanager: `ssh -L 9093:127.0.0.1:9093 <admin>@internal-docker`, then open
  `http://127.0.0.1:9093`.
- Initial dashboards are `Monitoring Overview` and `Host Details` (CPU, memory,
  load, filesystem free space, network throughput, failed allowlisted systemd
  units, and Alertmanager reachability).

## Known phase-1 limitations

- Single central Prometheus/Alertmanager instance on `internal-docker`:
  internal-docker failure is not detectable by this stack itself, and its
  local Alloy cannot push while the central stack is down. An external
  uptime/heartbeat service is intentionally out of scope for this PR.
- The private receiver requires the operator-managed NetBird Custom DNS Zone
  and correct distribution groups; if a peer cannot resolve
  `monitoring.overlay.<home_domain>`, its writes fail until the
  zone/record is fixed. Live overlay DNS, Caddy certificate
  issuance, basic-auth, and remote-write connectivity must be verified during
  deployment.
- No Docker/container metrics, Telegraf, blackbox_exporter, Proxmox exporter,
  Loki, or backup-wrapper healthchecks yet. The textfile directory is created
  so later wrappers can publish metrics.
- Grafana has no alerting path; Grafana outages do not affect email alert
  delivery.
- Prometheus and Alertmanager UIs are loopback-only by design; there is no
  authenticated reverse proxy for them. Grafana is the only Caddy-published UI.
- SMTP delivery and live inventory reachability must be verified during
  deployment.

## Integration points for later monitoring PRs

- Shared settings and vault mapping live in
  `ansible/group_vars/all/monitoring.yml`; central role defaults live in
  `ansible/roles/monitoring/defaults/main.yml`.
- The central compose project is `monitoring`, directory
  `monitoring_compose_dir` (`/etc/compose/monitoring`), with service names
  `prometheus`, `alertmanager`, and `grafana`, network `monitoring`, and
  persistent volumes `prometheus_data`, `alertmanager_data`, `grafana_data`.
- Add Prometheus-native rule files under
  `ansible/roles/monitoring/files/rules/` (mounted at
  `/etc/prometheus/rules`) and Grafana dashboard JSON under
  `ansible/roles/monitoring/files/dashboards/` (provider path
  `/etc/grafana/dashboards`). Absence rules are generated into
  `prometheus/rules/absence-rules.yml` and overwritten each deploy.
- Central scrape jobs (self/Alertmanager) live in
  `ansible/roles/monitoring/templates/prometheus.yml.j2`; host telemetry is
  pushed by Alloy via remote write rather than centrally scraped.
- Host agents use `ansible/roles/monitoring_agent/`; its defaults hold the
  pinned Alloy release/checksums, WAL bounds, scrape addresses, and listener
  settings. `ansible/roles/node_exporter/` defaults hold its pinned release,
  collector allowlists, and textfile directory.
- Caddy blocks, including the private receiver and Grafana, live in
  `ansible/host_vars/internal-docker.yml`.
