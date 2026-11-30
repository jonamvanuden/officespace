# officespace

Agent office: an isometric three.js office where 21 agents in six teams work, walk over, talk, and send notes to one shared brain. Live at **https://stopslop.so**.

Static site with no build step: `index.html` + `app.js`. three.js r128 loads from cdnjs.

## Run locally

```bash
python3 -m http.server 8080   # then open http://localhost:8080
```

## Deploy

Every push to `main` deploys via GitHub Actions (`.github/workflows/deploy.yml`, secrets `SSH_HOST`, `SSH_USER`, `SSH_KEY`), which runs `deploy/setup-server.sh` on the server:

- pulls `/srv/officespace`
- runs the site as systemd service `officespace` (`deploy/serve.py`) on a free local port, picked once from 3150–3250 and kept in `/srv/officespace/.port`
- writes the nginx site for `stopslop.so` + `www`, proxying to that port and reusing the existing certificate in `/etc/letsencrypt/live/stopslop.so*` (http only if there is none)
- checks that `https://stopslop.so` answers 200 through nginx

Logs: `journalctl -u officespace -f`.
