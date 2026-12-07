#!/bin/bash
# Sets up the staff site on the server: Python 3.13 (through uv), the packages, Caddy and the two services, then starts them.
# deploy/launch.sh runs it as root after copying the code to /srv/bigbird and the data to /srv/bigbird/data:
#     sudo bash /srv/bigbird/deploy/server_setup.sh SITE_HOST PASSWORD
set -euo pipefail
SITE_HOST="$1"; PASSWORD="$2"
apt-get update -qq && apt-get install -y -qq curl ca-certificates > /dev/null
id bigbird > /dev/null 2>&1 || useradd --system --home /srv/bigbird --shell /usr/sbin/nologin bigbird
# Python 3.13, the version the results were made with
export UV_INSTALL_DIR=/usr/local/bin UV_PYTHON_INSTALL_DIR=/opt/uv-python
curl -LsSf https://astral.sh/uv/0.5.11/install.sh | sh > /dev/null
cd /srv/bigbird
uv venv --python 3.13 .venv > /dev/null
grep -v -E "^playwright|^pypdf" requirements.txt > /tmp/site_requirements.txt     # the tests' browser and PDF reader
uv pip install --python .venv/bin/python -r /tmp/site_requirements.txt -r deploy/requirements.txt
# Caddy, pinned
curl -LsSf https://github.com/caddyserver/caddy/releases/download/v2.8.4/caddy_2.8.4_linux_amd64.tar.gz | tar -xz -C /usr/local/bin caddy
mkdir -p /var/lib/caddy
umask 077
printf 'SITE_HOST=%s\nBIGBIRD_STAFF_PASSWORD=%s\n' "$SITE_HOST" "$PASSWORD" > /etc/bigbird-staff.env
umask 022
chown -R bigbird:bigbird /srv/bigbird
cp deploy/bigbird-staff.service deploy/caddy.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now bigbird-staff caddy
echo "Started. The site plans the demo's moments first (a few minutes): journalctl -u bigbird-staff -f"
