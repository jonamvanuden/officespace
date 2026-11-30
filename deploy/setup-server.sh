#!/usr/bin/env bash
# One-time setup of officespace on the server (run as root on diskreta18).
# Uses the same read-only GitHub token setup as the other /srv sites.
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/jonamvanuden/officespace.git}"
DIR=/srv/officespace

if [ -d "$DIR/.git" ]; then
  git -C "$DIR" pull --ff-only
else
  git clone "$REPO_URL" "$DIR"
fi

ln -sf "$DIR/deploy/stopslop.so.conf" /etc/nginx/sites-enabled/stopslop.so.conf
nginx -t
systemctl reload nginx

echo "nginx is serving stopslop.so from $DIR."
echo "Once DNS points here, run: certbot --nginx -d stopslop.so -d www.stopslop.so"
