"""
Bluesky Jetstream firehose -> ClickHouse (medallion: bronze / silver / gold).

  bronze_events : every raw Jetstream event for the subscribed collections
  silver_posts  : parsed post creates + extracted terms (unigrams, bigrams, #tags)
  gold_*        : per-minute / per-hour counts, built by ClickHouse materialized views

Credentials come from the env file (/etc/stopslop/trends.env): CH_URL, CH_USER, CH_PASSWORD, CH_DATABASE.
Settings come from STATE_DIR/config.json (edited from the dashboard, reloaded live).
Status goes to STATE_DIR/status.json (read by the dashboard).

  python listener.py            # run
  python listener.py --migrate  # apply schema.sql and exit
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import re
import signal
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import urlencode

import common

log = logging.getLogger("listener")

JETSTREAM_HOSTS = [
    "jetstream2.us-east.bsky.network",
    "jetstream1.us-east.bsky.network",
    "jetstream1.us-west.bsky.network",
    "jetstream2.us-west.bsky.network",
]
POST_COLLECTION = "app.bsky.feed.post"
REPOST_COLLECTION = "app.bsky.feed.repost"
CURSOR_REWIND_US = 5_000_000  # replay 5s on reconnect
MAX_BATCH = 20_000

# --------------------------------------------------------------------------- text

URL_RE = re.compile(r"https?://\S+|www\.\S+", re.I)
MENTION_RE = re.compile(r"@[\w.\-]+")
HASHTAG_RE = re.compile(r"#(\w{2,64})", re.UNICODE)
TOKEN_RE = re.compile(r"[^\W\d_][\w'’\-]*[^\W_]|[^\W\d_]", re.UNICODE)

BASE_STOPWORDS = frozenset("""
a an the and or but if then so of to in on at by for from with without about as is are was were be been being
am do does did doing have has had having i me my we our you your he him his she her it its they them their this
that these those what which who whom whose when where why how all any both each few more most other some such no
nor not only own same than too very can will just don should now not im it's i'm dont don't youre you're its
there here up down out over under again further once also get got like one would could really much even still
lol yeah oh ok okay new back go going see know think make time people day way want need good well
der die das und oder aber ist sind war ein eine einer eines einem einen ich du er sie es wir ihr mit von zu im
in auf für fur nicht auch noch nur wie was wenn dann den dem des bei aus an am als so da hat haben wird werden
mal schon ja nein doch man sich mir mich dir dich uns euch
de het een en of maar is zijn was wat die dat dit ik je jij hij zij we wij ze met van voor op aan naar niet ook
nog maar als dan er om te bij uit tot al wel geen nu
""".split())


class TextRules:
    def __init__(self, extra_stopwords=(), ban_terms=()):
        self.stop = BASE_STOPWORDS | {w.lower() for w in extra_stopwords}
        self.ban = {w.lower() for w in ban_terms}

    def extract(self, text: str) -> tuple[list[str], list[str]]:
        """(terms, hashtags); each term once per post (document frequency)."""
        stop = self.stop
        text = MENTION_RE.sub(" ", URL_RE.sub(" ", text))
        tags = sorted({"#" + t.lower() for t in HASHTAG_RE.findall(text)} - self.ban)
        text = HASHTAG_RE.sub(" | ", text)   # hashtags break bigrams
        tokens = [t.lower().replace("’", "'") for t in TOKEN_RE.findall(text)]
        terms = set(tags)
        terms.update(t for t in tokens if len(t) > 2 and t not in stop)
        for a, b in zip(tokens, tokens[1:]):
            if len(a) > 2 and len(b) > 2 and a not in stop and b not in stop:
                terms.add(f"{a} {b}")
        return sorted(terms - self.ban), tags


def created_at_iso(v) -> str | None:
    if not isinstance(v, str):
        return None
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if not 1971 <= dt.year <= 2100:
        return None
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# --------------------------------------------------------------------------- medallion transforms

def to_bronze(evt: dict, raw: str) -> dict:
    c = evt.get("commit") or {}
    return {"time_us": int(evt.get("time_us") or 0), "kind": str(evt.get("kind") or ""),
            "did": str(evt.get("did") or ""), "collection": str(c.get("collection") or ""),
            "operation": str(c.get("operation") or ""), "raw": raw}


def to_silver(evt: dict, rules: TextRules, langs_filter: set[str] | None) -> dict | None:
    if evt.get("kind") != "commit":
        return None
    c = evt.get("commit") or {}
    if c.get("operation") != "create" or c.get("collection") != POST_COLLECTION:
        return None
    rec = c.get("record") or {}
    text = rec.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    langs = [str(l).lower()[:16] for l in (rec.get("langs") or []) if l][:5]
    lang = langs[0].split("-")[0][:8] if langs else "?"
    if langs_filter and lang not in langs_filter:
        return None
    did, rkey = str(evt.get("did")), str(c.get("rkey"))
    terms, tags = rules.extract(text)
    return {"uri": f"at://{did}/{POST_COLLECTION}/{rkey}", "did": did, "rkey": rkey,
            "time_us": int(evt.get("time_us") or time.time() * 1_000_000),
            "created_at": created_at_iso(rec.get("createdAt")), "lang": lang, "langs": langs,
            "text": text, "is_reply": 1 if rec.get("reply") else 0, "has_embed": 1 if rec.get("embed") else 0,
            "hashtags": tags, "terms": terms, **post_links(rec)}


def _uri(v) -> str:
    return v if isinstance(v, str) and v.startswith("at://") else ""


def post_links(rec: dict) -> dict:
    """Reply parent/root and quoted post, so stories can be rebuilt as trees."""
    reply = rec.get("reply") if isinstance(rec.get("reply"), dict) else {}
    embed = rec.get("embed") if isinstance(rec.get("embed"), dict) else {}
    quote = ""
    et = embed.get("$type", "")
    if et == "app.bsky.embed.record":
        quote = _uri((embed.get("record") or {}).get("uri"))
    elif et == "app.bsky.embed.recordWithMedia":
        quote = _uri(((embed.get("record") or {}).get("record") or {}).get("uri"))
    if quote and "/app.bsky.feed.post/" not in quote:
        quote = ""   # quoted lists/feeds/starter packs are not posts
    return {"reply_parent": _uri((reply.get("parent") or {}).get("uri")),
            "reply_root": _uri((reply.get("root") or {}).get("uri")), "quote_uri": quote}


def to_side_tables(evt: dict, batch: "Batch") -> None:
    """Reposts, post deletions and handle changes (for story trees, galaxy accounts and deletion handling)."""
    kind = evt.get("kind")
    t = int(evt.get("time_us") or 0)
    did = str(evt.get("did") or "")
    if kind == "identity":
        h = (evt.get("identity") or {}).get("handle")
        if isinstance(h, str) and h:
            batch.handles.append({"did": did, "handle": h[:253].lower(), "time_us": t})
        return
    if kind != "commit":
        return
    c = evt.get("commit") or {}
    col, op = c.get("collection"), c.get("operation")
    if col == REPOST_COLLECTION and op == "create":
        subj = _uri(((c.get("record") or {}).get("subject") or {}).get("uri"))
        if subj:
            batch.reposts.append({"uri": f"at://{did}/{REPOST_COLLECTION}/{c.get('rkey')}", "did": did,
                                  "subject_uri": subj, "time_us": t})
    elif col == POST_COLLECTION and op == "delete":
        batch.deletes.append({"uri": f"at://{did}/{POST_COLLECTION}/{c.get('rkey')}", "time_us": t})


class RecentSet:
    """Bounded LRU of uris so replayed events after a reconnect don't double-count in gold."""
    def __init__(self, cap: int = 200_000):
        self.cap, self.d = cap, OrderedDict()

    def add(self, k: str) -> bool:
        if k in self.d:
            return False
        self.d[k] = None
        if len(self.d) > self.cap:
            self.d.popitem(last=False)
        return True


@dataclass
class Batch:
    bronze: list = field(default_factory=list)
    silver: list = field(default_factory=list)
    reposts: list = field(default_factory=list)
    deletes: list = field(default_factory=list)
    handles: list = field(default_factory=list)
    cursor: int = 0


def handle_message(raw: str, batch: Batch, seen: RecentSet, rules: TextRules, langs: set[str] | None) -> None:
    evt = json.loads(raw)
    t = evt.get("time_us")
    if isinstance(t, int) and t > batch.cursor:
        batch.cursor = t
    batch.bronze.append(to_bronze(evt, raw))
    row = to_silver(evt, rules, langs)
    if row and seen.add(row["uri"]):
        batch.silver.append(row)
    to_side_tables(evt, batch)


def build_url(host: str, cursor: int | None, collections: list[str]) -> str:
    params = [("wantedCollections", c) for c in collections]
    if cursor:
        params.append(("cursor", str(max(cursor - CURSOR_REWIND_US, 0))))
    return f"wss://{host}/subscribe?{urlencode(params)}"


# --------------------------------------------------------------------------- listener

class Listener:
    def __init__(self, ch: common.ClickHouse):
        self.ch = ch
        self.batch, self.seen = Batch(), RecentSet()
        self.stop, self.full = asyncio.Event(), asyncio.Event()
        self.ws = None
        self.cfg_mtime = -1.0
        self.apply_config(force=True)
        self.status = {"started_at": time.time(), "pid": os.getpid(), "connected": False, "host": None,
                       "cursor": None, "lag_s": None, "events_total": 0, "posts_total": 0,
                       "events_per_s": 0.0, "posts_per_s": 0.0, "last_flush": None, "last_error": None,
                       "last_error_at": None, "reconnects": 0, "config": None}
        self._last_flush_t = time.monotonic()

    def apply_config(self, force=False) -> None:
        try:
            m = os.path.getmtime(common.config_path())
        except OSError:
            m = 0.0
        if not force and m == self.cfg_mtime:
            return
        self.cfg_mtime = m
        cfg = common.load_config()
        old_cols = getattr(self, "cfg", {}).get("collections")
        self.cfg = cfg
        self.rules = TextRules(cfg["extra_stopwords"], cfg["ban_terms"])
        self.langs = set(cfg["langs"]) or None
        if not force:
            log.info("config reloaded")
            if old_cols != cfg["collections"] and self.ws is not None:
                log.info("collections changed -> reconnecting")
                asyncio.get_running_loop().create_task(self.ws.close())

    def error(self, msg: str) -> None:
        self.status["last_error"], self.status["last_error_at"] = msg[:500], time.time()

    def write_status(self) -> None:
        self.status["config"] = self.cfg
        try:
            common.write_json_atomic(common.status_path(), self.status)
        except OSError as e:
            log.warning("cannot write status: %s", e)

    async def flush(self) -> None:
        b = self.batch
        self.batch = Batch(cursor=b.cursor)
        if b.bronze:
            for attempt in range(5):
                try:
                    # bronze first: if silver fails, bronze still holds everything for a backfill
                    await asyncio.to_thread(self.ch.insert, "bronze_events", b.bronze)
                    await asyncio.to_thread(self.ch.insert, "silver_posts", b.silver)
                    for table, rows in (("silver_reposts", b.reposts), ("silver_deletes", b.deletes),
                                        ("silver_handles", b.handles)):
                        await asyncio.to_thread(self.ch.insert, table, rows)
                    break
                except common.ClickHouseError as e:
                    self.error(f"ClickHouse write: {e}")
                    log.warning("ClickHouse write failed (attempt %d): %s", attempt + 1, e)
                    await asyncio.sleep(2 ** attempt)
            else:
                log.error("dropped batch of %d events; restart resumes from the last saved event", len(b.bronze))
        now = time.monotonic()
        dt = max(now - self._last_flush_t, 1e-6)
        self._last_flush_t = now
        s = self.status
        s["events_total"] += len(b.bronze)
        s["posts_total"] += len(b.silver)
        s["events_per_s"] = round(len(b.bronze) / dt, 1)
        s["posts_per_s"] = round(len(b.silver) / dt, 1)
        s["cursor"] = b.cursor or None
        s["lag_s"] = round(time.time() - b.cursor / 1e6, 1) if b.cursor else None
        s["last_flush"] = time.time()
        if b.bronze:
            log.info("bronze +%d silver +%d | lag %ss", len(b.bronze), len(b.silver), s["lag_s"])
        self.write_status()

    async def _flusher(self) -> None:
        while not self.stop.is_set():
            try:
                await asyncio.wait_for(self.full.wait(), timeout=float(self.cfg["flush_every"]))
            except asyncio.TimeoutError:
                pass
            self.full.clear()
            self.apply_config()
            await self.flush()

    async def _consume(self) -> None:
        import websockets

        backoff, hosts = 1.0, JETSTREAM_HOSTS[:]
        while not self.stop.is_set():
            host = hosts[0]
            try:
                cursor = self.batch.cursor or await asyncio.to_thread(self.get_cursor)
                url = build_url(host, cursor, self.cfg["collections"])
                log.info("connecting %s", url)
                async with websockets.connect(url, max_size=2**22, ping_interval=20,
                                              ping_timeout=30, open_timeout=15) as ws:
                    self.ws, backoff = ws, 1.0
                    self.status.update(connected=True, host=host)
                    async for msg in ws:
                        try:
                            handle_message(msg, self.batch, self.seen, self.rules, self.langs)
                        except (ValueError, TypeError, AttributeError) as e:
                            log.debug("bad event: %s", e)
                        if len(self.batch.bronze) >= MAX_BATCH:
                            self.full.set()
                        if self.stop.is_set():
                            break
                    if not self.stop.is_set():
                        log.info("connection closed by %s", host)
                        self.ws = None
                        self.status["connected"] = False
                        await asyncio.sleep(1)
                        continue  # clean close (e.g. config change) -> reconnect, same host
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.error(f"{host}: {e}")
                log.warning("connection to %s lost: %s", host, e)
            self.ws = None
            self.status["connected"] = False
            if self.stop.is_set():
                break
            self.status["reconnects"] += 1
            hosts.append(hosts.pop(0))
            delay = min(backoff, 60) * (0.5 + random.random())
            log.info("reconnecting in %.1fs", delay)
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
            backoff *= 2

    def get_cursor(self) -> int | None:
        rows = self.ch.query("SELECT toUInt64(max(time_us)) AS c FROM bronze_events")
        return int(rows[0]["c"]) if rows and rows[0]["c"] else None

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.stop.set)
            except NotImplementedError:
                pass
        self.write_status()
        tasks = [asyncio.create_task(self._consume()), asyncio.create_task(self._flusher())]
        await self.stop.wait()
        tasks[0].cancel()
        self.full.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.flush()
        self.status["connected"] = False
        self.status["stopped_at"] = time.time()
        self.write_status()
        log.info("stopped; cursor=%s", self.batch.cursor)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env-file", default=common.ENV_FILE)
    ap.add_argument("--migrate", action="store_true", help="apply schema.sql and exit")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    common.load_env(a.env_file)
    ch = common.ClickHouse()
    if a.migrate:
        n = common.migrate(ch, os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql"))
        print(f"schema ok ({n} statements)")
        return
    asyncio.run(Listener(ch).run())


if __name__ == "__main__":
    main()
