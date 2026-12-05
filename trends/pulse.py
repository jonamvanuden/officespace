"""
Public "pulse" data for stopslop.so/pulse: trending terms grouped into clusters by co-occurrence.

Only aggregate numbers and terms leave this module — never post text, handles or DIDs.
Hidden terms (ban_terms in the dashboard settings) are excluded here too.
"""
from __future__ import annotations

import math
import threading
import time

import common

WINDOW_MIN = 60          # "now"
BASELINE_MIN = 24 * 60   # compared against
HISTORY_H = 6            # cluster trajectory shown on the page
STEP_MIN = 10
TOP_TERMS = 90
MAX_CLUSTERS = 12
MAX_MEMBERS = 9
CACHE_S = 60

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def get_pulse(ch: common.ClickHouse, lang: str = "") -> dict:
    lang = lang if (lang.isalnum() and len(lang) <= 8) else ""
    now = time.time()
    with _lock:
        hit = _cache.get(lang)
        if hit and now - hit[0] < CACHE_S:
            return hit[1]
    data = build_pulse(ch, lang)
    with _lock:
        _cache[lang] = (now, data)
    return data


def build_pulse(ch: common.ClickHouse, lang: str) -> dict:
    now = int(time.time())
    r0 = now - WINDOW_MIN * 60
    b0 = r0 - BASELINE_MIN * 60
    h0 = now - HISTORY_H * 3600
    ban = common.load_config()["ban_terms"]
    lc = "({lang:String} = '' OR lang = {lang:String})"

    tot = ch.query(f"""
        SELECT toUInt64(sumIf(n, bucket >= toDateTime({{r0:UInt32}}))) AS rp,
               toUInt64(sumIf(n, bucket <  toDateTime({{r0:UInt32}}))) AS bp,
               toUInt64(sumIf(n, bucket >= toDateTime({{m5:UInt32}}))) AS last5
        FROM gold_posts_minute WHERE bucket >= toDateTime({{b0:UInt32}}) AND {lc}""",
        r0=r0, b0=b0, m5=now - 6 * 60, lang=lang)[0]
    rp, bp = max(tot["rp"], 1), tot["bp"]

    volume = ch.query(f"""
        SELECT toUInt32(toUnixTimestamp(toStartOfInterval(bucket, toIntervalMinute(5)))) AS t, toUInt64(sum(n)) AS n
        FROM gold_posts_minute WHERE bucket >= toDateTime({{h0:UInt32}}) AND {lc}
        GROUP BY t ORDER BY t""", h0=h0, lang=lang)

    langs = ch.query("""
        SELECT lang, toUInt64(sum(n)) AS n FROM gold_posts_minute
        WHERE bucket >= toDateTime({r0:UInt32}) GROUP BY lang ORDER BY n DESC LIMIT 8""", r0=r0)

    terms = ch.query(f"""
        SELECT term,
               toUInt64(sumIf(n, bucket >= toDateTime({{r0:UInt32}}))) AS recent,
               toUInt64(sumIf(n, bucket <  toDateTime({{r0:UInt32}}))) AS base,
               (recent / {rp}) / ((base + 1) / ({bp} + 1)) AS lift
        FROM gold_term_minute
        WHERE bucket >= toDateTime({{b0:UInt32}}) AND {lc} AND term NOT IN {{ban:Array(String)}}
        GROUP BY term HAVING recent >= 15
        ORDER BY lift * log(recent + 1) DESC LIMIT {TOP_TERMS}""", r0=r0, b0=b0, lang=lang, ban=ban)
    top = [t["term"] for t in terms]

    pairs, series = [], []
    if top:
        pairs = ch.query(f"""
            SELECT p.1 AS a, p.2 AS b, toUInt64(count()) AS n FROM (
                SELECT arrayIntersect(terms, {{top:Array(String)}}) AS t FROM silver_posts
                WHERE event_time >= toDateTime({{r0:UInt32}}) AND {lc} AND hasAny(terms, {{top:Array(String)}})
            )
            ARRAY JOIN arrayFlatten(arrayMap(i -> arrayMap(j -> (t[i], t[j]), arraySlice(arrayEnumerate(t), i + 1)),
                                             arrayEnumerate(t))) AS p
            GROUP BY a, b HAVING n >= 3 ORDER BY n DESC LIMIT 3000""", top=top, r0=r0, lang=lang)
        series = ch.query(f"""
            SELECT term, toUInt32(toUnixTimestamp(toStartOfInterval(bucket, toIntervalMinute({STEP_MIN})))) AS t,
                   toUInt64(sum(n)) AS n
            FROM gold_term_minute WHERE bucket >= toDateTime({{h0:UInt32}}) AND {lc} AND term IN {{top:Array(String)}}
            GROUP BY term, t""", top=top, h0=h0, lang=lang)

    authors = []
    if top:
        authors = ch.query(f"""
            SELECT term, toUInt64(uniq(did)) AS authors, round(avg(is_reply), 3) AS reply_share FROM (
                SELECT did, is_reply, arrayJoin(arrayIntersect(terms, {{top:Array(String)}})) AS term FROM silver_posts
                WHERE event_time >= toDateTime({{r0:UInt32}}) AND {lc} AND hasAny(terms, {{top:Array(String)}})
            ) GROUP BY term""", top=top, r0=r0, lang=lang)

    clusters, links = cluster_terms(terms, pairs)
    attach_series(clusters, series, h0, now)
    attach_term_stats(clusters, series, authors, h0, now)
    return {
        "generated_at": now,
        "lang": lang,
        "window_min": WINDOW_MIN,
        "baseline_min": BASELINE_MIN,
        "posts_window": tot["rp"],
        "posts_per_min": round(tot["last5"] / 6, 1),
        "posts_per_min_baseline": round(bp / BASELINE_MIN, 1),
        "volume": volume,
        "langs": langs,
        "clusters": clusters,
        "links": links,
        "rising": sorted(({"term": t["term"], "recent": t["recent"], "lift": round(t["lift"], 2)} for t in terms),
                         key=lambda x: -x["lift"])[:24],
    }


def cluster_terms(terms: list[dict], pairs: list[dict]) -> tuple[list[dict], list[dict]]:
    """Greedy agglomeration on the overlap coefficient: n(a,b) / min(n(a), n(b))."""
    info = {t["term"]: t for t in terms}
    edges = []
    for p in pairs:
        a, b = sorted((p["a"], p["b"]))
        if a == b or a not in info or b not in info:
            continue
        w = p["n"] / max(1, min(info[a]["recent"], info[b]["recent"]))
        edges.append((w, a, b, p["n"]))
    merged: dict[tuple[str, str], tuple[float, int]] = {}
    for w, a, b, n in edges:     # arrayIntersect order can produce (a,b) and (b,a)
        ow, on = merged.get((a, b), (0.0, 0))
        merged[(a, b)] = (max(w, ow), n + on)
    edges = sorted(((w, a, b, n) for (a, b), (w, n) in merged.items()), reverse=True)

    parent = {t: t for t in info}
    size = {t: 1 for t in info}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for w, a, b, _ in edges:
        if w < 0.18:
            break
        ra, rb = find(a), find(b)
        if ra != rb and size[ra] + size[rb] <= MAX_MEMBERS:
            if size[ra] < size[rb]:
                ra, rb = rb, ra
            parent[rb] = ra
            size[ra] += size[rb]

    groups: dict[str, list[dict]] = {}
    for t in info.values():
        groups.setdefault(find(t["term"]), []).append(t)

    clusters = []
    for members in groups.values():
        members.sort(key=lambda m: -m["recent"])
        recent = sum(m["recent"] for m in members)
        base = sum(m["base"] for m in members)
        lift = sum(m["lift"] * m["recent"] for m in members) / max(recent, 1)
        score = lift * math.log(recent + 1) * (1 + 0.15 * (len(members) - 1))
        clusters.append({
            "label": pick_label(members),
            "score": round(score, 2),
            "lift": round(lift, 2),
            "mentions": recent,
            "mentions_baseline_per_window": round(base * WINDOW_MIN / BASELINE_MIN, 1),
            "terms": [{"term": m["term"], "recent": m["recent"], "lift": round(m["lift"], 2)} for m in members],
        })
    clusters = [c for c in clusters if c["lift"] >= 1.1]   # only things that are actually rising
    clusters.sort(key=lambda c: -c["score"])
    clusters = clusters[:MAX_CLUSTERS]
    for i, c in enumerate(clusters):
        c["id"] = i

    where = {m["term"]: c["id"] for c in clusters for m in c["terms"]}
    links = [{"a": a, "b": b, "n": n, "w": round(w, 3)} for w, a, b, n in edges[:400]
             if a in where and b in where and w >= 0.12]
    return clusters, links


def pick_label(members: list[dict]) -> str:
    """Prefer a phrase or #tag that covers the cluster, else its biggest term."""
    top_n = members[0]["recent"]
    for m in members:
        if (" " in m["term"] or m["term"].startswith("#")) and m["recent"] >= top_n * 0.5:
            return m["term"]
    return members[0]["term"]


def attach_series(clusters: list[dict], series: list[dict], h0: int, now: int) -> None:
    steps = list(range(h0 - h0 % (STEP_MIN * 60), now + 1, STEP_MIN * 60))
    per_term: dict[str, dict[int, int]] = {}
    for r in series:
        per_term.setdefault(r["term"], {})[r["t"]] = r["n"]
    for c in clusters:
        pts = [sum(per_term.get(m["term"], {}).get(t, 0) for m in c["terms"]) for t in steps]
        c["series"] = pts
        peak = max(pts) if pts else 0
        cur = pts[-2] if len(pts) > 1 else (pts[-1] if pts else 0)  # last *complete* step
        prev = pts[-8] if len(pts) >= 8 else (pts[0] if pts else 0)   # ~1 h earlier
        c["progress"] = round(cur / peak, 3) if peak else 0.0          # how close to its 6 h peak
        c["velocity"] = round((cur - prev) / max(prev, 1), 3)          # growth vs ~1 h ago
    for c in clusters:
        c["series_start"] = steps[0] if steps else h0
        c["series_step_min"] = STEP_MIN


def attach_term_stats(clusters: list[dict], series: list[dict], authors: list[dict], h0: int, now: int) -> None:
    """Per-term extras for the city view: unique authors, reply share, velocity, freshness, 6 h series."""
    steps = list(range(h0 - h0 % (STEP_MIN * 60), now + 1, STEP_MIN * 60))
    per_term: dict[str, dict[int, int]] = {}
    for r in series:
        per_term.setdefault(r["term"], {})[r["t"]] = r["n"]
    who = {a["term"]: a for a in authors}
    for c in clusters:
        for m in c["terms"]:
            pts = [per_term.get(m["term"], {}).get(t, 0) for t in steps]
            cur = pts[-2] if len(pts) > 1 else 0
            prev = pts[-8] if len(pts) >= 8 else (pts[0] if pts else 0)
            mean = sum(pts) / len(pts) if pts else 0
            a = who.get(m["term"], {})
            m["authors"] = a.get("authors", 0)
            m["reply_share"] = a.get("reply_share", 0.0)
            m["velocity"] = round((cur - prev) / max(prev, 1), 3)
            m["fresh"] = round(cur / mean, 3) if mean else 0.0      # activity now vs. its 6 h average
            m["series"] = pts
