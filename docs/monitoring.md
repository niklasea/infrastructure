# Monitoring

Host monitoring and alerting use a push architecture. Central Prometheus,
Alertmanager, and Grafana run on `internal-docker`, with Caddy providing the
private remote-write receiver. Alloy host agents push over the private NetBird overlay; Alertmanager emails directly, and Grafana only shows dashboards.

## Components

- **Alloy agents** (`monitoring_agent` role, Alloy 1.23.0): collect host metrics with Alloy's built-in `prometheus.exporter.unix` (standard `node_*` metrics, allowlisted systemd units, filesystem/netdev filters, textfile dir `/var/lib/alloy/textfile_collector`) and scrape Alloy as `job="alloy"`.
  Both jobs carry `host`/`instance`, `job`, `role`, optional `zone`, and push
  with a bounded WAL (~15m); Alloy runs unprivileged with hardened systemd isolation and a loopback-only HTTP listener.
- **Prometheus**: remote-write receiver; scrapes itself and Alertmanager; retains 30 days / 10GB with a 20m out-of-order window.
- **Caddy receiver**: exact `POST /api/v1/write` only, with TLS and basic auth
  on `monitoring.overlay.<home_domain>`, proxying to loopback Prometheus and returning `404` otherwise; no public DNS record is added.
- **Alertmanager**: emails via external SMTP. **Grafana**: read-only dashboards.
- **Absence rules**: generated from the positive NetBird-peer inventory selection used by the agent play.

## Operator setup

### Required vault values

Add a new `vault_monitoring` mapping to encrypted
`ansible/group_vars/all/vault` (do not reuse Vaultwarden credentials or commit
plaintext secrets):

```yaml
vault_monitoring:
  alert_recipient: "ops@example.com"
  smtp:
    host: "smtp.example.com"
    port: 587
    from: "monitoring@example.com"
    username: "monitoring@example.com"
    password: "<SMTP password>"
  grafana_admin_password: "<Grafana admin password>"
  grafana_secret_key: "<stable random Grafana secret key>"
  remote_write_password: "<shared Alloy remote-write password>"
  remote_write_password_hash: "$2a$14$...<bcrypt hash of remote_write_password>"
```

- Generate `grafana_secret_key` once (`openssl rand -hex 32`) and keep it stable; rotating it can make existing Grafana secrets unreadable.
- Generate the shared agent password and bcrypt hash with
  `caddy hash-password`. Agents share this credential and are trusted to
  submit any `host` label, so keep the receiver private to the overlay; to
  rotate, update both fields and rerun the playbook.
- SMTP uses STARTTLS by default; for implicit TLS (port 465), set
  `monitoring_alertmanager_smtp.force_implicit_tls: true` in
  `ansible/group_vars/all/monitoring.yml`.

### Private NetBird DNS

In **Networking > DNS > Zones**:

1. Create and enable zone `overlay.<home_domain>`, distributed to groups with
   all monitored peers, including `internal-docker`.
2. Add IPv4 `A` record `monitoring.overlay.<home_domain>` pointing at
   `internal-docker`'s reserved NetBird overlay IPv4 (`netbird status`).
3. Confirm peers resolve the name and reach `internal-docker` over HTTPS.

`internal-docker` and `dns01`/`dns02` enable NetBird DNS management. Existing
peers that previously ran with `--disable-dns=true` (notably `dns01`/`dns02`)
keep that setting because `netbird up` ignores flags on a connected daemon.
Reconnect them once manually after deploying:

```sh
sudo netbird down && sudo netbird up --disable-dns=false
```

Fresh joins such as `internal-docker` already get `--disable-dns=false`; the
role does not automate this reconnect.

## Deploy and validate

```sh
cd ansible
ansible-playbook --syntax-check main.yml
ansible-playbook main.yml --ask-vault-pass
```

Optional native checks on rendered files (no custom validator/monitoring CI):

```sh
promtool check config <rendered-prometheus.yml>
promtool check rules <rendered-host-alerts.yml> <rendered-absence-rules.yml>
amtool check-config <rendered-alertmanager.yml>
alloy validate <rendered-config.alloy>
```

## Alerts

- `HostTelemetryMissing`: generated automatically from the positive
  NetBird-peer host selection.
- `NodeExporterDown` (`up{job="node"}`) detects built-in unix exporter scrape
  failure; `AlloySelfScrapeFailed` (`up{job="alloy"}`) detects self-scrape
  failure.
- Filesystem low-space and memory-pressure warning/critical alerts,
  allowlisted systemd unit failures, and monitoring self-health alerts.
- Pair-specific filesystem/memory warning inhibition and
  `HostTelemetryMissing` inhibition of other host alerts. Thresholds and
  durations live in the Prometheus rule files; absence windows are defaults.

## Access

- Grafana: `https://grafana.<local_domain>`, user `admin` and `vault_monitoring.grafana_admin_password`.
- Prometheus: `ssh -L 9090:127.0.0.1:9090 <admin>@internal-docker`, then `http://127.0.0.1:9090`.
- Alertmanager: `ssh -L 9093:127.0.0.1:9093 <admin>@internal-docker`, then `http://127.0.0.1:9093`.

## Limitations

- Single central stack with no external heartbeat; central failure is not detectable by this stack itself.
- No Docker/container metrics, Telegraf, Proxmox exporter, Loki, or backup wrapper metrics yet.
- Grafana is dashboard-only. Verify private DNS, Caddy TLS/basic auth, remote write, SMTP, and host reachability live during deployment.
