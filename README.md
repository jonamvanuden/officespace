# officespace

Agent office: an isometric three.js office where 21 agents in six teams work, walk over, talk, and send notes to one shared brain. Live at **https://stopslop.so**.

Static site with no build step: `index.html` + `app.js`. three.js r128 loads from cdnjs.

## Run locally

```bash
python3 -m http.server 8080   # then open http://localhost:8080
```

## Deploy

Served by nginx from `/srv/officespace` on the server.

- First time: `sudo bash deploy/setup-server.sh`, then point DNS for `stopslop.so` (A record for `@` and `www`) at the server and run `certbot --nginx -d stopslop.so -d www.stopslop.so`.
- Updates: `git -C /srv/officespace pull`. Static files need no restart.
