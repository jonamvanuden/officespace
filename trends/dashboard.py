"""
Trends dashboard backend for stopslop.so/dashboard (stdlib only), run by systemd behind nginx.

Env (from /etc/stopslop/trends.env): DASH_USER, DASH_PASSWORD, DASH_SECRET, CH_URL, CH_USER, CH_PASSWORD, CH_DATABASE
Usage: python3 dashboard.py --port 3260
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import shutil
import subprocess
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import common
import galaxy
import pulse
import stories

HERE = os.path.dirname(os.path.abspath(__file__))
SERVICE = "bsky-listener"
COOKIE = "ss_trends"
SESSION_TTL = 14 * 24 * 3600
LAYER_TABLES = ["bronze_events", "silver_posts", "gold_term_minute", "gold_posts_minute", "gold_term_hour"]

_fails: dict[str, list[float]] = {}
_fails_lock = threading.Lock()


# --------------------------------------------------------------------------- auth

def secret() -> bytes:
    return (os.environ.get("DASH_SECRET") or os.environ.get("DASH_PASSWORD", "")).encode()


def make_session(user: str) -> str:
    exp = str(int(time.time()) + SESSION_TTL)
    sig = hmac.new(secret(), f"{user}|{exp}".encode(), hashlib.sha256).hexdigest()
    return f"{user}|{exp}|{sig}"


def check_session(value: str | None) -> str | None:
    try:
        user, exp, sig = (value or "").split("|")
    except ValueError:
        return None
    good = hmac.new(secret(), f"{user}|{exp}".encode(), hashlib.sha256).hexdigest()
    if hmac.compare_digest(sig, good) and int(exp) > time.time() and user == os.environ.get("DASH_USER"):
        return user
    return None


def too_many_fails(ip: str) -> bool:
    now = time.time()
    with _fails_lock:
        recent = [t for t in _fails.get(ip, []) if now - t < 900]
        _fails[ip] = recent
        return len(recent) >= 8


def note_fail(ip: str) -> None:
    with _fails_lock:
        _fails.setdefault(ip, []).append(time.time())


# --------------------------------------------------------------------------- listener service

def systemctl(*args: str, sudo=False) -> tuple[int, str]:
    exe = shutil.which("systemctl")
    if not exe:
        return 127, "systemctl not available here"
    cmd = (["sudo", "-n", exe] if sudo else [exe]) + list(args)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        return p.returncode, (p.stdout + p.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, "timed out"


def listener_status() -> dict:
    st = common.read_json(common.status_path(), {})
    _, active = systemctl("is-active", SERVICE)
    code, since = systemctl("show", SERVICE, "-p", "ActiveEnterTimestamp", "--value")
    states = {"active", "inactive", "failed", "activating", "deactivating", "reloading"}
    lf = st.get("last_flush")
    return {"service": active if active in states else "unknown", "service_since": (since or None) if code == 0 else None,
            "stale": bool(lf and time.time() - lf > 60), **st}


# --------------------------------------------------------------------------- queries

def lang_clause(col="lang"):
    return f"({{lang:String}} = '' OR {col} = {{lang:String}})"


def step_for(hours: float, points=240) -> int:
    return max(1, int(hours * 60 / points))


def q_overview(ch, p):
    hours = clamp(p, "hours", 6, 1, 24 * 60)
    since = int(time.time() - hours * 3600)
    lang = p.get("lang", "")
    step = step_for(hours)
    series = ch.query(f"""
        SELECT toUInt32(toUnixTimestamp(toStartOfInterval(bucket, toIntervalMinute({{step:UInt32}})))) AS t,
               toUInt64(sum(n)) AS n
        FROM gold_posts_minute WHERE bucket >= toDateTime({{since:UInt32}}) AND {lang_clause()}
        GROUP BY t ORDER BY t""", step=step, since=since, lang=lang)
    langs = ch.query("""
        SELECT lang, toUInt64(sum(n)) AS n FROM gold_posts_minute
        WHERE bucket >= toDateTime({since:UInt32}) GROUP BY lang ORDER BY n DESC LIMIT 12""", since=since)
    return {"step_min": step, "series": series, "langs": langs}


KIND_SQL = {"all": "1", "tags": "startsWith(term, '#')",
            "phrases": "position(term, ' ') > 0", "words": "NOT startsWith(term, '#') AND position(term, ' ') = 0"}


def q_trending(ch, p):
    recent = clamp(p, "recent", 15, 1, 24 * 60)
    base = clamp(p, "baseline", 360, 10, 30 * 24 * 60)
    now = int(time.time())
    r0, b0 = now - recent * 60, now - recent * 60 - base * 60
    kind = KIND_SQL.get(p.get("kind", "all"), "1")
    ban = common.load_config()["ban_terms"]
    args = dict(r0=r0, b0=b0, lang=p.get("lang", ""), ban=ban,
                min=clamp(p, "min", 10, 1, 100000), limit=clamp(p, "limit", 50, 1, 500))
    totals = ch.query(f"""
        SELECT toUInt64(sumIf(n, bucket >= toDateTime({{r0:UInt32}}))) AS rp,
               toUInt64(sumIf(n, bucket <  toDateTime({{r0:UInt32}}))) AS bp
        FROM gold_posts_minute WHERE bucket >= toDateTime({{b0:UInt32}}) AND {lang_clause()}""", **args)[0]
    rows = ch.query(f"""
        SELECT term,
               toUInt64(sumIf(n, bucket >= toDateTime({{r0:UInt32}}))) AS recent,
               toUInt64(sumIf(n, bucket <  toDateTime({{r0:UInt32}}))) AS base,
               round((recent / {max(totals['rp'], 1)}) / ((base + 1) / ({totals['bp']} + 1)), 2) AS lift
        FROM gold_term_minute
        WHERE bucket >= toDateTime({{b0:UInt32}}) AND {lang_clause()} AND {kind}
          AND term NOT IN {{ban:Array(String)}}
        GROUP BY term HAVING recent >= {{min:UInt32}}
        ORDER BY lift DESC, recent DESC LIMIT {{limit:UInt32}}""", **args)
    return {"recent_posts": totals["rp"], "baseline_posts": totals["bp"], "terms": rows}


def q_top(ch, p):
    """Most frequent terms in a window (no baseline) — the 'volume' view."""
    minutes = clamp(p, "minutes", 60, 1, 30 * 24 * 60)
    kind = KIND_SQL.get(p.get("kind", "all"), "1")
    return {"terms": ch.query(f"""
        SELECT term, toUInt64(sum(n)) AS n FROM gold_term_minute
        WHERE bucket >= toDateTime({{since:UInt32}}) AND {lang_clause()} AND {kind}
          AND term NOT IN {{ban:Array(String)}}
        GROUP BY term ORDER BY n DESC LIMIT {{limit:UInt32}}""",
        since=int(time.time()) - minutes * 60, lang=p.get("lang", ""),
        ban=common.load_config()["ban_terms"], limit=clamp(p, "limit", 50, 1, 500))}


def q_term(ch, p):
    term = (p.get("term") or "").strip().lower()
    if not term:
        raise ValueError("term is required")
    hours = clamp(p, "hours", 24, 1, 24 * 90)
    since = int(time.time() - hours * 3600)
    table = "gold_term_hour" if hours > 72 else "gold_term_minute"
    step = max(60, step_for(hours)) if table == "gold_term_hour" else step_for(hours)
    lang = p.get("lang", "")
    series = ch.query(f"""
        SELECT toUInt32(toUnixTimestamp(toStartOfInterval(bucket, toIntervalMinute({{step:UInt32}})))) AS t,
               toUInt64(sum(n)) AS n
        FROM {table} WHERE term = {{term:String}} AND bucket >= toDateTime({{since:UInt32}}) AND {lang_clause()}
        GROUP BY t ORDER BY t""", term=term, since=since, step=step, lang=lang)
    by_lang = ch.query(f"""
        SELECT lang, toUInt64(sum(n)) AS n FROM {table}
        WHERE term = {{term:String}} AND bucket >= toDateTime({{since:UInt32}}) GROUP BY lang ORDER BY n DESC LIMIT 8""",
        term=term, since=since)
    sample_since = max(since, int(time.time()) - 48 * 3600)   # samples from silver, last 48h max
    posts = ch.query(f"""
        SELECT did, rkey, lang, text, toUInt32(toUnixTimestamp(event_time)) AS t FROM silver_posts
        WHERE event_time >= toDateTime({{since:UInt32}}) AND has(terms, {{term:String}}) AND {lang_clause()}
        ORDER BY event_time DESC LIMIT 25""", term=term, since=sample_since, lang=lang)
    return {"term": term, "step_min": step, "series": series, "langs": by_lang, "posts": posts}


def q_layers(ch, p):
    parts = ch.query("""
        SELECT table, toUInt64(sum(rows)) AS rows, toUInt64(sum(data_compressed_bytes)) AS bytes,
               toUInt64(sum(data_uncompressed_bytes)) AS raw_bytes, toUInt32(count()) AS parts
        FROM system.parts WHERE database = {db:String} AND active GROUP BY table""", db=ch.database)
    by = {r["table"]: r for r in parts}
    fresh = ch.query("""
        SELECT
          (SELECT toUInt32(toUnixTimestamp(max(event_time))) FROM bronze_events WHERE event_time > now() - INTERVAL 2 DAY) AS bronze,
          (SELECT toUInt32(toUnixTimestamp(max(event_time))) FROM silver_posts  WHERE event_time > now() - INTERVAL 2 DAY) AS silver,
          (SELECT toUInt32(toUnixTimestamp(max(bucket)))     FROM gold_posts_minute WHERE bucket > now() - INTERVAL 2 DAY) AS gold""")[0]
    out = []
    for t in LAYER_TABLES:
        layer = t.split("_")[0]
        r = by.get(t, {"rows": 0, "bytes": 0, "raw_bytes": 0, "parts": 0})
        out.append({"table": t, "layer": layer, **{k: r[k] for k in ("rows", "bytes", "raw_bytes", "parts")},
                    "latest": fresh.get(layer) or None})
    return {"tables": out}


def clamp(p, key, default, lo, hi) -> int:
    try:
        return int(max(lo, min(hi, float(p.get(key, default)))))
    except ValueError:
        return default


QUERIES = {"/api/overview": q_overview, "/api/trending": q_trending, "/api/top": q_top,
           "/api/term": q_term, "/api/layers": q_layers}


# --------------------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "stopslop-trends"
    ch: common.ClickHouse

    def log_message(self, fmt, *args):
        pass

    # helpers
    def ip(self) -> str:
        return (self.headers.get("X-Real-IP") or self.client_address[0]).strip()

    def user(self) -> str | None:
        c = SimpleCookie(self.headers.get("Cookie", ""))
        return check_session(c[COOKIE].value if COOKIE in c else None)

    def send_file(self, name: str, ctype: str) -> None:
        with open(os.path.join(HERE, name), "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, code: int, data, cookie: str | None = None, cache: str = "no-store") -> None:
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", cache)
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self) -> dict:
        if "application/json" not in self.headers.get("Content-Type", ""):
            raise ValueError("JSON body required")
        n = min(int(self.headers.get("Content-Length") or 0), 1_000_000)
        return json.loads(self.rfile.read(n) or b"{}")

    def cookie(self, value: str, max_age: int) -> str:
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return f"{COOKIE}={value}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Strict{secure}"

    # routes
    def do_GET(self):  # noqa: N802
        u = urlparse(self.path)
        if u.path in ("/dashboard", "/dashboard/"):
            return self.send_file("dashboard.html", "text/html; charset=utf-8")
        if u.path in ("/pulse", "/pulse/"):
            return self.send_file("pulse.html", "text/html; charset=utf-8")
        for page in ("city", "story", "galaxy", "globe"):
            if u.path in (f"/{page}", f"/{page}/"):
                return self.send_file(f"{page}.html", "text/html; charset=utf-8")
        if u.path in ("/api/public/stories", "/api/public/story", "/api/public/galaxy"):
            p = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/api/public/stories":
                    data = stories.list_stories(self.ch)
                elif u.path == "/api/public/story":
                    data = stories.get_story(self.ch, p.get("uri", ""))
                else:
                    data = galaxy.get_galaxy(self.ch, p.get("lang", ""))
            except ValueError as e:
                return self.send_json(404, {"error": str(e)})
            except common.ClickHouseError:
                return self.send_json(503, {"error": "trend data is offline right now"})
            return self.send_json(200, data, cache="public, max-age=30")
        if u.path == "/api/public/pulse":
            p = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                data = pulse.get_pulse(self.ch, p.get("lang", ""))
            except common.ClickHouseError:
                return self.send_json(503, {"error": "trend data is offline right now"})
            return self.send_json(200, data, cache="public, max-age=30")
        if u.path == "/api/me":
            return self.send_json(200, {"user": self.user()})
        if not self.user():
            return self.send_json(401, {"error": "login required"})
        p = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/status":
                return self.send_json(200, {"listener": listener_status(), "clickhouse": self.ch.ping()})
            if u.path == "/api/config":
                return self.send_json(200, common.load_config())
            if u.path in QUERIES:
                return self.send_json(200, QUERIES[u.path](self.ch, p))
        except (common.ClickHouseError, ValueError) as e:
            return self.send_json(502 if isinstance(e, common.ClickHouseError) else 400, {"error": str(e)})
        self.send_json(404, {"error": "not found"})

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        try:
            data = self.body()
        except (ValueError, json.JSONDecodeError) as e:
            return self.send_json(400, {"error": str(e)})

        if path == "/api/login":
            ip = self.ip()
            if too_many_fails(ip):
                return self.send_json(429, {"error": "too many attempts, try again in 15 minutes"})
            want_u, want_p = os.environ.get("DASH_USER", ""), os.environ.get("DASH_PASSWORD", "")
            ok = bool(want_u and want_p) and hmac.compare_digest(str(data.get("user", "")), want_u) \
                and hmac.compare_digest(str(data.get("password", "")), want_p)
            if not ok:
                note_fail(ip)
                time.sleep(0.5)
                return self.send_json(401, {"error": "wrong username or password"})
            return self.send_json(200, {"user": want_u}, self.cookie(make_session(want_u), SESSION_TTL))
        if path == "/api/logout":
            return self.send_json(200, {"ok": True}, self.cookie("", 0))

        if not self.user():
            return self.send_json(401, {"error": "login required"})
        try:
            if path in ("/api/listener/start", "/api/listener/stop", "/api/listener/restart"):
                action = path.rsplit("/", 1)[1]
                code, out = systemctl(action, SERVICE, sudo=True)
                if code:
                    return self.send_json(500, {"error": out or f"systemctl {action} failed ({code})"})
                time.sleep(1)
                return self.send_json(200, {"ok": True, "listener": listener_status()})
            if path == "/api/config":
                cfg = common.clean_config(data)
                common.write_json_atomic(common.config_path(), cfg)
                return self.send_json(200, cfg)
            if path in ("/api/ban", "/api/unban"):
                term = str(data.get("term", "")).strip().lower()
                if not term:
                    raise ValueError("term is required")
                cfg = common.load_config()
                ban = set(cfg["ban_terms"])
                ban.add(term) if path == "/api/ban" else ban.discard(term)
                cfg = common.clean_config({"ban_terms": sorted(ban)})
                common.write_json_atomic(common.config_path(), cfg)
                return self.send_json(200, cfg)
        except ValueError as e:
            return self.send_json(400, {"error": str(e)})
        except OSError as e:
            return self.send_json(500, {"error": f"cannot save config: {e}"})
        self.send_json(404, {"error": "not found"})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=3260)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--env-file", default=common.ENV_FILE)
    a = ap.parse_args()
    common.load_env(a.env_file)
    if not (os.environ.get("DASH_USER") and os.environ.get("DASH_PASSWORD")):
        print("warning: DASH_USER / DASH_PASSWORD not set — nobody can log in", flush=True)
    Handler.ch = common.ClickHouse()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"trends dashboard on {a.host}:{a.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
