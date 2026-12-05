"""
"Birth of a viral story": the most-interacted posts of the last hours, rebuilt as reply / quote / repost trees.

Public data only (Bluesky posts and reposts are public). Deleted posts are excluded; handles and post text are
only shown while `public_people` is on in the dashboard settings.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict

import common
import people
import pulse

WINDOW_H = 6
MAX_POSTS = 6000
MAX_REPOSTS = 2500
CACHE_S = 60
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def _cached(key, fn):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_S:
            return hit[1]
    data = fn()
    with _lock:
        _cache[key] = (now, data)
        if len(_cache) > 300:
            _cache.clear()
    return data


def post_link(uri: str) -> str:
    try:
        _, _, did, _, rkey = uri.split("/", 4)
        return f"https://bsky.app/profile/{did}/post/{rkey}"
    except ValueError:
        return ""


def did_of(uri: str) -> str:
    parts = uri.split("/")
    return parts[2] if len(parts) > 2 else ""


def list_stories(ch: common.ClickHouse) -> dict:
    return _cached("list", lambda: _list_stories(ch))


def _list_stories(ch):
    since = int(time.time()) - WINDOW_H * 3600
    rows = ch.query("""
        SELECT subject AS uri, toUInt64(count()) AS n, toUInt64(uniq(did)) AS people,
               toUInt64(countIf(k = 1)) AS replies, toUInt64(countIf(k = 2)) AS quotes, toUInt64(countIf(k = 3)) AS reposts
        FROM (
            SELECT reply_root AS subject, did, toUInt8(1) AS k FROM silver_posts
              WHERE event_time >= toDateTime({s:UInt32}) AND reply_root != ''
            UNION ALL
            SELECT quote_uri, did, toUInt8(2) FROM silver_posts
              WHERE event_time >= toDateTime({s:UInt32}) AND quote_uri != ''
            UNION ALL
            SELECT subject_uri, did, toUInt8(3) FROM silver_reposts
              WHERE event_time >= toDateTime({s:UInt32})
        )
        WHERE subject NOT IN (SELECT uri FROM silver_deletes)
        GROUP BY subject ORDER BY n DESC LIMIT 12""", s=since)
    uris = [r["uri"] for r in rows]
    roots = {r["uri"]: r for r in ch.query("""
        SELECT uri, text, lang, toUInt32(toUnixTimestamp(event_time)) AS t FROM silver_posts
        WHERE uri IN {u:Array(String)}""", u=uris)} if uris else {}
    show = people.show_people()
    names = people.label_accounts(ch, [did_of(u) for u in uris])
    stories = []
    for r in rows:
        root = roots.get(r["uri"], {})
        stories.append({**{k: r[k] for k in ("uri", "n", "people", "replies", "quotes", "reposts")},
                        "author": names.get(did_of(r["uri"])), "link": post_link(r["uri"]) if show else "",
                        "text": (root.get("text") or "")[:280] if show else "", "t": root.get("t")})
    return {"generated_at": int(time.time()), "window_h": WINDOW_H, "stories": stories}


def get_story(ch: common.ClickHouse, uri: str) -> dict:
    if not (uri.startswith("at://") and "/app.bsky.feed.post/" in uri and len(uri) < 300):
        raise ValueError("not a post uri")
    return _cached("story:" + uri, lambda: _story(ch, uri))


def _story(ch, uri):
    since = int(time.time()) - 7 * 86400
    gone = {r["uri"] for r in ch.query("SELECT uri FROM silver_deletes WHERE uri = {u:String}", u=uri)}
    if gone:
        raise ValueError("this post was deleted")
    root = (ch.query("""SELECT did, text, terms, toUInt64(time_us) AS t FROM silver_posts
                        WHERE uri = {u:String} LIMIT 1""", u=uri) or [{}])[0]

    posts, reposts, frontier, known = [], [], [uri], {uri}
    for _ in range(4):                       # quote chains become new sub-roots, a few levels deep
        if not frontier or len(posts) >= MAX_POSTS:
            break
        batch = ch.query("""
            SELECT uri, did, reply_parent, reply_root, quote_uri, toUInt64(time_us) AS t, terms FROM silver_posts
            WHERE event_time >= toDateTime({s:UInt32})
              AND (reply_root IN {f:Array(String)} OR quote_uri IN {f:Array(String)})
              AND uri NOT IN (SELECT uri FROM silver_deletes)
            ORDER BY t LIMIT {lim:UInt32}""", s=since, f=frontier, lim=MAX_POSTS - len(posts))
        reposts += ch.query("""
            SELECT did, subject_uri, toUInt64(time_us) AS t FROM silver_reposts
            WHERE event_time >= toDateTime({s:UInt32}) AND subject_uri IN {f:Array(String)}
            ORDER BY t LIMIT {lim:UInt32}""", s=since, f=frontier, lim=max(0, MAX_REPOSTS - len(reposts)))
        fresh = [p for p in batch if p["uri"] not in known]
        posts += fresh
        known.update(p["uri"] for p in fresh)
        frontier = [p["uri"] for p in fresh if p["quote_uri"] and not p["reply_root"]]
    return build_tree(ch, uri, root, posts, reposts)


def build_tree(ch, uri, root, posts, reposts):
    posts.sort(key=lambda p: p["t"])
    t0 = root.get("t") or (min([p["t"] for p in posts] + [r["t"] for r in reposts] or [time.time() * 1e6]) - 1e6)
    idx = {uri: 0}
    for i, p in enumerate(posts, 1):
        idx[p["uri"]] = i
    accounts: dict[str, int] = {}

    def acct(did):
        return accounts.setdefault(did, len(accounts))

    acct(did_of(uri))
    parent, kind, tt, who, terms_of = [-1], [0], [0], [0], [root.get("terms") or []]
    for p in posts:
        par = idx.get(p["reply_parent"]) if p["reply_parent"] in idx else (
            idx.get(p["quote_uri"]) if p["quote_uri"] in idx and not p["reply_root"] else idx.get(p["reply_root"], 0))
        parent.append(par if par is not None else 0)
        kind.append(1 if p["reply_root"] else 2)
        tt.append(max(0, round((p["t"] - t0) / 1e6, 1)))
        who.append(acct(p["did"]))
        terms_of.append(p.get("terms") or [])
    for r in reposts:
        parent.append(idx.get(r["subject_uri"], 0))
        kind.append(3)
        tt.append(max(0, round((r["t"] - t0) / 1e6, 1)))
        who.append(acct(r["did"]))
        terms_of.append([])
    n = len(parent)
    for i in range(1, n):                     # parents must exist before children for the replay
        if parent[i] >= i:
            parent[i] = 0

    sub = [1] * n
    for i in range(n - 1, 0, -1):
        sub[parent[i]] += sub[i]
    depth = [0] * n
    for i in range(1, n):
        depth[i] = depth[parent[i]] + 1

    # amplifiers: accounts whose posts pulled in the most follow-on interactions
    pull: dict[int, float] = defaultdict(float)
    first: dict[int, float] = {}
    for i in range(1, n):
        if kind[i] != 3:
            pull[who[i]] += sub[i] - 1
            first.setdefault(who[i], tt[i])
    amps = sorted(((v, a) for a, v in pull.items() if v > 0), reverse=True)[:6]

    # crossings: first moment the story shows up inside another trend cluster
    term2c = {}
    try:
        for c in pulse.get_pulse(ch)["clusters"]:
            for t in c["terms"]:
                term2c.setdefault(t["term"], c["label"])
    except common.ClickHouseError:
        pass
    home = next((term2c[t] for t in terms_of[0] if t in term2c), None)
    crossed: dict[str, float] = {}
    for i in range(1, n):
        for t in terms_of[i]:
            c = term2c.get(t)
            if c and c != home and c not in crossed:
                crossed[c] = tt[i]
    crossings = sorted(({"cluster": c, "t": t} for c, t in crossed.items()), key=lambda x: x["t"])[:8]
    if home is None and crossings:
        home = crossings.pop(0)["cluster"]

    total = max(1, n - 1)
    top3 = {a for _, a in amps[:3]}
    covered = [False] * n                     # share of the story that sits under the top-3 amplifiers
    for i in range(1, n):
        covered[i] = covered[parent[i]] or (who[i] in top3 and kind[i] != 3)
    conc = sum(covered) / total
    uniq = (len(accounts) - 1) / total
    shape = "CONCENTRATED" if conc > .6 or uniq < .4 else "BROAD · ORGANIC" if conc < .35 and uniq > .7 else "MIXED"

    inv = {v: k for k, v in accounts.items()}
    want = [inv[0]] + [inv[a] for _, a in amps]
    names = people.label_accounts(ch, want)
    show = people.show_people()
    return {
        "uri": uri, "link": post_link(uri) if show else "",
        "root": {"author": names.get(inv[0]), "text": (root.get("text") or "")[:400] if show else "",
                 "t": int(t0 / 1e6), "captured": bool(root), "cluster": home},
        "nodes": {"parent": parent, "kind": kind, "t": tt, "acct": who, "depth": depth},
        "duration": max(tt) if tt else 0,
        "counts": {"replies": kind.count(1), "quotes": kind.count(2), "reposts": kind.count(3), "accounts": len(accounts)},
        "amplifiers": [{"account": names.get(inv[a]), "acct": a, "pulled": int(v), "first_t": first.get(a, 0)} for v, a in amps],
        "crossings": crossings,
        "shape": {"verdict": shape, "concentration": round(conc, 3), "unique_ratio": round(uniq, 3)},
    }
