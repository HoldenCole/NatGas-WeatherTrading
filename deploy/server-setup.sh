#!/bin/bash
# Installs the real-money trial on a fresh Ubuntu server. It starts switched off: no bet is placed until you run `ngwx-real on`.
set -euo pipefail
REPO=https://github.com/HoldenCole/NatGas-WeatherTrading
BRANCH=claude/intelligent-hopper-cw8p4e
APP=/opt/ngwx

[ "$(id -u)" = 0 ] || { echo "Run this as root (add sudo in front)."; exit 1; }
echo "Installing what it needs (a brand-new server may take a few minutes)..."
cloud-init status --wait >/dev/null 2>&1 || true              # let a new server finish its own updates first
export DEBIAN_FRONTEND=noninteractive
apt-get -o DPkg::Lock::Timeout=300 update -q >/dev/null
apt-get -o DPkg::Lock::Timeout=300 install -y -q git curl ca-certificates python3-venv >/dev/null
id ngwx >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin ngwx
timedatectl set-ntp true 2>/dev/null || true                 # Kalshi rejects orders if the clock is off by 30 seconds

[ -d $APP ] || git clone -q --depth 1 --branch "$BRANCH" "$REPO" $APP
python3 -m venv $APP/.venv
$APP/.venv/bin/pip install -q -r $APP/deploy/requirements.txt
$APP/.venv/bin/pip install -q --no-deps -e $APP

cat > /etc/systemd/system/ngwx-real.service <<UNIT
[Unit]
Description=Small real-money trial of Favourites on Kalshi
After=network-online.target
Wants=network-online.target

[Service]
User=ngwx
ExecStart=$APP/.venv/bin/python -m ngwx.real run
Restart=always
RestartSec=30
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=/home/ngwx

[Install]
WantedBy=multi-user.target
UNIT

cat > /usr/local/bin/ngwx-real <<'TOOL'
#!/bin/bash
# The trial's commands: setup, check, test, on, off, status, report, log, update.
[ "$(id -u)" = 0 ] || exec sudo "$0" "$@"
me() { runuser -u ngwx -- env HOME=/home/ngwx /opt/ngwx/.venv/bin/python -m ngwx.real "$@"; }
case "${1:-}" in
  setup)  systemctl stop ngwx-real 2>/dev/null; me setup && systemctl enable -q --now ngwx-real && echo "Running, switched off. Start real bets with: ngwx-real on" ;;
  on)     me on && { systemctl is-active -q ngwx-real || systemctl enable -q --now ngwx-real; } ;;
  log)    journalctl -u ngwx-real -n "${2:-40}" --no-pager -o cat ;;
  update) me off && git -C /opt/ngwx pull -q --ff-only && /opt/ngwx/.venv/bin/pip install -q -r /opt/ngwx/deploy/requirements.txt && systemctl restart ngwx-real && echo "Updated and switched off. Turn it back on with: ngwx-real on" ;;
  run|"") echo "Use one of: setup, check, test, on, off, status, report, log, update" ;;
  *)      me "$@" ;;
esac
TOOL
chmod 755 /usr/local/bin/ngwx-real
systemctl daemon-reload
echo "Installed. Next: ngwx-real setup"
