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

## Trend discoverer (`trends/`, live at `/dashboard`)

A Bluesky Jetstream firehose listener that writes into ClickHouse using a medallion layout, plus a password-protected dashboard at **https://stopslop.so/dashboard**.

- `trends/listener.py`: systemd service `bsky-listener`. Writes every raw event to **bronze** (`bronze_events`) and every parsed post with its extracted terms to **silver** (`silver_posts`). **Gold** (`gold_term_minute`, `gold_posts_minute`, `gold_term_hour`) is kept up to date by ClickHouse materialized views. After a restart it resumes from the last saved event.
- `trends/dashboard.py` + `dashboard.html`: systemd service `stopslop-trends-dashboard`, which nginx proxies for `/dashboard` and `/api/`. Shows listener status with start/stop/restart, posts per minute, trending terms (spiking or most used), a term explorer with sample posts, layer sizes, and settings: languages, collections, stopwords and hidden terms. The listener reloads settings live.
- `trends/schema.sql`: migrated on every deploy.
- `deploy/setup-trends.sh`: run by `setup-server.sh`. Installs ClickHouse locally (ports 18123/19000, 127.0.0.1 only, max 35% of RAM), sets up the venv in `/opt/stopslop-trends/venv` and the systemd units, and adds a sudoers rule so the dashboard can control the listener.

**Secrets** are kept in `/etc/stopslop/trends.env` on the server, never in git. The file is generated on first deploy with random passwords:

```
DASH_USER / DASH_PASSWORD   dashboard login
DASH_SECRET                 session signing key
CH_URL / CH_USER / CH_PASSWORD / CH_DATABASE
```
After you edit it, run `systemctl restart bsky-listener stopslop-trends-dashboard`. To use a remote ClickHouse, point `CH_URL` at it; the local install is then skipped.

Settings live in `/var/lib/stopslop-trends/config.json`, edited from the dashboard. Logs: `journalctl -u bsky-listener -f`.

### Signal Globe (`/globe`): hub for the public views

`trends/globe.html` is an information planet: a holographic Earth (1° land mask embedded in the page, no texture download) that you can rotate and zoom. Geography is only used where it is real:

- **surface beacons** sit at the real coordinates of places that appear in trending terms (built-in gazetteer of ~150 countries and cities, EN/DE/NL names). They show what people are talking about, never where they are.
- **satellites** are topic clusters. A cluster that mentions a place is tethered above it; the rest orbit.
- **the equator ring** is the language mix, clearly labeled as language, not location.
- **arcs** with moving particles connect clusters that share posts.

Click a satellite or beacon for details and links into Pulse, City, Story and Galaxy. `/globe?demo=1` shows generated data.

### Public trend pulse (`/pulse`)

`trends/pulse.html` is a public three.js view of the trends, in a sci-fi HUD style. Trending terms are grouped into clusters based on which terms appear together in silver posts (`trends/pulse.py`). Each cluster shows its lift, its growth over the last hour and how close it is to its 6-hour peak; a co-occurrence graph links related clusters. Data comes from `GET /api/public/pulse` (no login, cached 60 s). Only terms and counts are returned, never post text or accounts, and hidden terms from the dashboard are left out. Open `/pulse?demo=1` to see it with generated data; `?lang=en` filters by language.

`trends/city.html` (`/city`) is the Internet City view, built from the same data. Districts are clusters and buildings are topics: height is mentions, width is unique authors, construction speed is acceleration, lit windows are recent activity, traffic between districts follows shared posts, and demolition marks topics that are losing attention. A construction log lists what changed. `/city?demo=1` runs a live simulation.

`trends/story.html` (`/story`, Story Genesis) rebuilds the most-interacted posts of the last 6 h as reply / quote / repost trees (`trends/stories.py`). You can replay a story at 10×, 100× or 1000× speed. Side panels show who started it, which accounts pulled in the most follow-on interactions, when it crossed into other trend clusters, and whether the spread was broad or concentrated in a few accounts.

`trends/galaxy.html` (`/galaxy`, Attention Galaxy) shows each cluster as a galaxy of the accounts talking about it (`trends/galaxy.py`). Brightness is velocity, particles between galaxies are cross-community flow and a pulsing ring marks an emerging cluster. Fly into a galaxy to see its keywords, emerging narratives, most active accounts and most-shared original posts.

For these views the listener also stores reply/quote links on silver posts plus `silver_reposts`, `silver_deletes` (deleted posts are hidden everywhere) and `silver_handles`. Handles that aren't known yet are looked up through Bluesky's public profile API. The dashboard setting *Public pages may show Bluesky handles and public post text* switches the public views to anonymous ids with no post text.

Local dev: `TRENDS_STATE_DIR=/tmp/trends python3 trends/dashboard.py --port 3260 --env-file ./trends.env`
