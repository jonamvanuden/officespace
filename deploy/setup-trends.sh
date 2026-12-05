#!/usr/bin/env bash
# Trend discoverer on the server (called by setup-server.sh on every deploy, as root):
#  - secrets in /etc/stopslop/trends.env (created once with generated passwords, never overwritten)
#  - local ClickHouse (installed if CH_URL points at this machine), database + user, schema migration
#  - Python venv for the listener, systemd units bsky-listener + stopslop-trends-dashboard
#  - writes the dashboard port to /var/lib/stopslop-trends/.dashport (nginx config reads it)
set -euo pipefail

REPO=/srv/officespace
DIR=$REPO/trends
ENV_FILE=/etc/stopslop/trends.env
STATE=/var/lib/stopslop-trends
VENV=/opt/stopslop-trends/venv
SVC_USER=stopslop-trends
CH_HTTP_PORT=18123   # non-default ports so ClickHouse can't collide with php-fpm (9000) & co.
CH_TCP_PORT=19000

# ------------------------------------------------------------------ user, dirs, secrets
id -u $SVC_USER >/dev/null 2>&1 || useradd --system --home-dir $STATE --shell /usr/sbin/nologin $SVC_USER
install -d -o $SVC_USER -g $SVC_USER -m 750 $STATE
install -d -o root -g $SVC_USER -m 750 /etc/stopslop

gen() { head -c 64 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | cut -c1-"${1:-28}"; }
if [ ! -f $ENV_FILE ]; then
  cat > $ENV_FILE <<EOF
# stopslop.so trend discoverer — secrets (not in git).
# After editing: systemctl restart bsky-listener stopslop-trends-dashboard
#   (a changed CH_PASSWORD for the local ClickHouse is applied on the next deploy)
DASH_USER=admin
DASH_PASSWORD=$(gen 20)
DASH_SECRET=$(gen 48)
CH_URL=http://127.0.0.1:$CH_HTTP_PORT
CH_USER=bsky
CH_PASSWORD=$(gen 28)
CH_DATABASE=bsky
EOF
  echo "created $ENV_FILE — dashboard login is DASH_USER / DASH_PASSWORD from that file"
fi
chown root:$SVC_USER $ENV_FILE
chmod 640 $ENV_FILE
set -a; . $ENV_FILE; set +a

# ------------------------------------------------------------------ disk guard
apt-get clean -q 2>/dev/null || true   # cached .deb downloads only
free_gb=$(df -BG --output=avail / | tail -1 | tr -dc '0-9')
if [ "${free_gb:-0}" -lt 3 ]; then
  echo "✗ only ${free_gb} GB free on / — not starting ClickHouse / the listener. Biggest folders:"
  du -xh --max-depth=2 / 2>/dev/null | sort -rh | head -25 | sed 's/^/   /'
  journalctl --disk-usage 2>/dev/null | sed 's/^/   /'
  docker system df 2>/dev/null | sed 's/^/   /' || true
  exit 1
fi

# ------------------------------------------------------------------ ClickHouse (only when it should run here)
if [[ "$CH_URL" =~ ^https?://(127\.0\.0\.1|localhost)(:|/|$) ]]; then
  if ! command -v clickhouse-server >/dev/null; then
    echo "installing ClickHouse…"
    export DEBIAN_FRONTEND=noninteractive
    apt-get install -y -q apt-transport-https ca-certificates curl gnupg >/dev/null
    curl -fsSL https://packages.clickhouse.com/rpm/lts/repodata/repomd.xml.key | gpg --dearmor --yes -o /usr/share/keyrings/clickhouse-keyring.gpg
    echo "deb [signed-by=/usr/share/keyrings/clickhouse-keyring.gpg arch=$(dpkg --print-architecture)] https://packages.clickhouse.com/deb stable main" \
      > /etc/apt/sources.list.d/clickhouse.list
    apt-get update -q >/dev/null
    apt-get install -y -q clickhouse-server clickhouse-client >/dev/null
  fi
  mkdir -p /etc/clickhouse-server/config.d /etc/clickhouse-server/users.d
  cat > /etc/clickhouse-server/config.d/stopslop.xml <<EOF
<!-- written by officespace/deploy/setup-trends.sh -->
<clickhouse>
  <listen_host replace="1">127.0.0.1</listen_host>
  <http_port replace="1">$CH_HTTP_PORT</http_port>
  <tcp_port replace="1">$CH_TCP_PORT</tcp_port>
  <mysql_port remove="1"/>
  <postgresql_port remove="1"/>
  <interserver_http_port remove="1"/>
  <max_server_memory_usage_to_ram_ratio>0.35</max_server_memory_usage_to_ram_ratio>
  <mark_cache_size>268435456</mark_cache_size>
</clickhouse>
EOF
  cat > /etc/clickhouse-server/users.d/stopslop.xml <<'EOF'
<!-- written by officespace/deploy/setup-trends.sh: local default user may create users (server listens on 127.0.0.1 only) -->
<clickhouse><users><default><access_management>1</access_management></default></users></clickhouse>
EOF
  ch_logs() {
    echo "---- clickhouse-server diagnostics"
    free -m | sed 's/^/   /'; df -h /var/lib | sed 's/^/   /'
    journalctl -u clickhouse-server -n 25 --no-pager | sed 's/^/   /'
    tail -n 40 /var/log/clickhouse-server/clickhouse-server.err.log 2>/dev/null | cut -c1-400 | sed 's/^/   /'
    ss -ltnp | grep -E ':(18123|19000|9000|8123|9009) ' | sed 's/^/   port in use: /' || true
  }
  systemctl enable --quiet clickhouse-server
  systemctl restart clickhouse-server || { ch_logs; exit 1; }
  for i in $(seq 1 60); do curl -fsS -o /dev/null "http://127.0.0.1:$CH_HTTP_PORT/ping" && break; sleep 1; done
  curl -fsS -o /dev/null "http://127.0.0.1:$CH_HTTP_PORT/ping" || { ch_logs; exit 1; }

  chq() { clickhouse-client --port $CH_TCP_PORT -q "$1"; }
  pw=${CH_PASSWORD//\'/\\\'}
  chq "CREATE DATABASE IF NOT EXISTS \`$CH_DATABASE\`"
  chq "CREATE USER IF NOT EXISTS \`$CH_USER\` IDENTIFIED WITH sha256_password BY '$pw' HOST LOCAL"
  chq "ALTER USER \`$CH_USER\` IDENTIFIED WITH sha256_password BY '$pw'"
  chq "GRANT ALL ON \`$CH_DATABASE\`.* TO \`$CH_USER\`"
  echo "ClickHouse up on 127.0.0.1:$CH_HTTP_PORT ($(df -h /var/lib/clickhouse | awk 'NR==2{print $4}') free disk)"
fi

# ------------------------------------------------------------------ venv + schema
if [ ! -x $VENV/bin/python ]; then
  mkdir -p "$(dirname $VENV)"
  python3 -m venv $VENV 2>/dev/null || { DEBIAN_FRONTEND=noninteractive apt-get install -y -q python3-venv >/dev/null; python3 -m venv $VENV; }
fi
$VENV/bin/pip install -q --disable-pip-version-check -r $DIR/requirements.txt
$VENV/bin/python $DIR/listener.py --env-file $ENV_FILE --migrate

[ -f $STATE/config.json ] || { echo '{}' > $STATE/config.json; chown $SVC_USER:$SVC_USER $STATE/config.json; }

# ------------------------------------------------------------------ dashboard port (chosen once)
port_free() { ! ss -ltnH "sport = :$1" | grep -q .; }
DPORT=$(cat $STATE/.dashport 2>/dev/null || true)
if [ -z "$DPORT" ] || { ! port_free "$DPORT" && ! systemctl is-active --quiet stopslop-trends-dashboard; }; then
  DPORT=""
  for p in $(seq 3251 3300); do port_free "$p" && { DPORT=$p; break; }; done
  [ -n "$DPORT" ] || { echo "no free port between 3251 and 3300"; exit 1; }
  echo "$DPORT" > $STATE/.dashport
fi

# ------------------------------------------------------------------ systemd
COMMON_ENV="Environment=TRENDS_ENV_FILE=$ENV_FILE TRENDS_STATE_DIR=$STATE PYTHONUNBUFFERED=1"
cat > /etc/systemd/system/bsky-listener.service <<EOF
[Unit]
Description=Bluesky Jetstream firehose -> ClickHouse (stopslop.so trends)
After=network-online.target clickhouse-server.service
Wants=network-online.target

[Service]
User=$SVC_USER
Group=$SVC_USER
$COMMON_ENV
WorkingDirectory=$DIR
ExecStart=$VENV/bin/python $DIR/listener.py --env-file $ENV_FILE
Restart=always
RestartSec=5
NoNewPrivileges=true
MemoryMax=1G

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/stopslop-trends-dashboard.service <<EOF
[Unit]
Description=stopslop.so/dashboard (trend discoverer)
After=network.target

[Service]
User=$SVC_USER
Group=$SVC_USER
$COMMON_ENV
WorkingDirectory=$DIR
ExecStart=$VENV/bin/python $DIR/dashboard.py --port $DPORT --env-file $ENV_FILE
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF

# the dashboard may start / stop / restart the listener, nothing else
SYSTEMCTL=$(command -v systemctl)
cat > /etc/sudoers.d/stopslop-trends <<EOF
$SVC_USER ALL=(root) NOPASSWD: $SYSTEMCTL start bsky-listener, $SYSTEMCTL stop bsky-listener, $SYSTEMCTL restart bsky-listener
EOF
chmod 440 /etc/sudoers.d/stopslop-trends
visudo -cf /etc/sudoers.d/stopslop-trends >/dev/null

systemctl daemon-reload
systemctl enable --quiet stopslop-trends-dashboard
systemctl restart stopslop-trends-dashboard
if ! systemctl is-enabled --quiet bsky-listener; then
  systemctl enable --quiet --now bsky-listener          # first install: start collecting
  echo "listener started"
else
  systemctl try-restart bsky-listener                    # new code; stays stopped if stopped from the dashboard
  echo "listener: $(systemctl is-active bsky-listener)"
fi

for i in $(seq 1 20); do curl -fsS -o /dev/null "http://127.0.0.1:$DPORT/api/me" && break; sleep 0.5; done
curl -fsS -o /dev/null "http://127.0.0.1:$DPORT/api/me" || { journalctl -u stopslop-trends-dashboard -n 30 --no-pager; exit 1; }
echo "dashboard up on 127.0.0.1:$DPORT"
