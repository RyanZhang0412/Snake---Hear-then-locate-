#!/usr/bin/env bash
# Configure Jetson Orin Nano Super as a static-IP, boot-autostart Ethernet acoustic sensor box.
# Usage: sudo bash scripts/setup_jetson_appliance.sh [STATIC_IP/PREFIX] [ICS_SECONDARY_IP/PREFIX] [ICS_GW]
set -euo pipefail

STATIC_CIDR="${1:-192.168.50.10/24}"
SECONDARY_CIDR="${2:-192.168.137.234/24}"
GATEWAY_IP="${3:-192.168.137.1}"
IFACE="${JETSON_ETH_IFACE:-enP8p1s0}"
REPO_DIR="${JETSON_REPO_DIR:-/home/jetson/projects/Snake---Hear-then-locate-}"
SERVICE_USER="${JETSON_USER:-jetson}"
# the code lives in src/ of the repository (older checkouts had it at the top level)
APP_DIR="${REPO_DIR}/src"; [[ -f "${APP_DIR}/app.py" ]] || APP_DIR="${REPO_DIR}"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0" >&2
  exit 1
fi

echo "==> Configuring static Ethernet profile on ${IFACE} (${STATIC_CIDR}, secondary ${SECONDARY_CIDR})"
CON_NAME="jetson-acoustic-static"
if nmcli -t -f NAME con show | grep -Fxq "${CON_NAME}"; then
  nmcli con mod "${CON_NAME}" \
    connection.interface-name "${IFACE}" \
    connection.autoconnect yes \
    connection.autoconnect-priority 100 \
    ipv4.method manual \
    ipv4.addresses "${STATIC_CIDR},${SECONDARY_CIDR}" \
    ipv4.gateway "${GATEWAY_IP}" \
    ipv4.dns "8.8.8.8 1.1.1.1" \
    ipv6.method ignore
else
  nmcli con add type ethernet ifname "${IFACE}" con-name "${CON_NAME}" \
    autoconnect yes \
    ipv4.method manual \
    ipv4.addresses "${STATIC_CIDR},${SECONDARY_CIDR}" \
    ipv4.gateway "${GATEWAY_IP}" \
    ipv4.dns "8.8.8.8 1.1.1.1" \
    ipv6.method ignore
  nmcli con mod "${CON_NAME}" connection.autoconnect-priority 100
fi

# Lower autoconnect priority on any old DHCP profiles for the same interface so static always wins on boot.
while IFS=: read -r name dev; do
  if [[ "${dev}" == "${IFACE}" && "${name}" != "${CON_NAME}" ]]; then
    nmcli con mod "${name}" connection.autoconnect-priority 10 || true
  fi
done < <(nmcli -t -f NAME,DEVICE con show)

nmcli con up "${CON_NAME}"
ip -4 -o addr show "${IFACE}"

echo "==> Installing systemd service hear-then-locate.service"
cat >/etc/systemd/system/hear-then-locate.service <<EOF
[Unit]
Description=Hear-then-Locate Dual-Array SPI Acoustic Sensor Server
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${SERVICE_USER}
WorkingDirectory=${APP_DIR}
ExecStart=${APP_DIR}/.venv/bin/python ${APP_DIR}/app.py --multiplayer --live --spi --bind 0.0.0.0 --port 8000 --ws-port 8765 --no-browser
Restart=always
RestartSec=3
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable hear-then-locate.service
systemctl restart hear-then-locate.service
sleep 3
systemctl --no-pager --full status hear-then-locate.service || true
echo "==> Done! Acoustic WS: ws://${STATIC_CIDR%/*}:8765 | HTTP: http://${STATIC_CIDR%/*}:8000"
