"""
"Galaxy of human attention": each trend cluster as a galaxy of the accounts talking about it, with its
keywords, most-interacted original posts, most active accounts, emerging narratives and cross-community flow.
"""
from __future__ import annotations

import threading
import time
from collections import Counter, defaultdict

import common
import people
import pulse
from stories import post_link

CACHE_S = 60
_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()


def get_galaxy(ch: common.ClickHouse, lang: str = "") -> dict:
    lang = lang if (lang.isalnum() and len(lang) <= 8) else ""
    now = time.time()
    with _lock:
        hit = _cache.get(lang)
        if hit and now - hit[0] < CACHE_S:
            return hit[1]
    data = build(ch, lang)
    with _lock:
        _cache[lang] = (now, data)
    return data


def build(ch, lang):
    base = pulse.get_pulse(ch, lang)
    clusters = base["clusters"]
    term2c = {}
    for c in clusters:
        for t in c["terms"]:
            term2c.setdefault(t["term"], c["id"])
    top = list(term2c)
    now = int(time.time())
    r0, s0 = now - 3600, now - 6 * 3600
    lc = "({lang:String} = '' OR lang = {lang:String})"

    authors, posts = [], []
    if top:
        authors = ch.query(f"""
            SELECT term, did, toUInt64(count()) AS n FROM (
                SELECT did, arrayJoin(arrayIntersect(terms, {{top:Array(String)}})) AS term FROM silver_posts
                WHERE event_time >= toDateTime({{r0:UInt32}}) AND {lc} AND hasAny(terms, {{top:Array(String)}}))
            GROUP BY term, did ORDER BY n DESC LIMIT 30 BY term""", top=top, r0=r0, lang=lang)
        posts = ch.query(f"""
            SELECT p.uri AS uri, p.did AS did, p.text AS text, arrayIntersect(p.terms, {{top:Array(String)}}) AS hit,
                   e.n AS n, toUInt32(toUnixTimestamp(p.event_time)) AS t
            FROM silver_posts AS p
            INNER JOIN (
                SELECT subject, toUInt64(count()) AS n FROM (
                    SELECT reply_root AS subject FROM silver_posts WHERE event_time >= toDateTime({{s0:UInt32}}) AND reply_root != ''
                    UNION ALL SELECT quote_uri FROM silver_posts WHERE event_time >= toDateTime({{s0:UInt32}}) AND quote_uri != ''
                    UNION ALL SELECT subject_uri FROM silver_reposts WHERE event_time >= toDateTime({{s0:UInt32}}))
                GROUP BY subject HAVING n >= 3
            ) AS e ON p.uri = e.subject
            WHERE p.event_time >= toDateTime({{s0:UInt32}}) AND p.reply_root = '' AND {lc}
              AND hasAny(p.terms, {{top:Array(String)}}) AND p.uri NOT IN (SELECT uri FROM silver_deletes)
            ORDER BY n DESC LIMIT 300""", top=top, s0=s0, lang=lang)

    per_c_auth: dict[int, Counter] = defaultdict(Counter)
    did_clusters: dict[str, set] = defaultdict(set)
    for a in authors:
        c = term2c.get(a["term"])
        if c is not None:
            per_c_auth[c][a["did"]] += a["n"]
            did_clusters[a["did"]].add(c)
    bridges = Counter()
    for cs in did_clusters.values():
        cs = sorted(cs)
        for i in range(len(cs)):
            for j in range(i + 1, len(cs)):
                bridges[(cs[i], cs[j])] += 1

    per_c_posts: dict[int, list] = defaultdict(list)
    for p in posts:
        votes = Counter(term2c[t] for t in p["hit"] if t in term2c)
        if votes:
            c = votes.most_common(1)[0][0]
            if len(per_c_posts[c]) < 4:
                per_c_posts[c].append(p)

    want = [d for c in per_c_auth.values() for d, _ in c.most_common(8)] + [p["did"] for ps in per_c_posts.values() for p in ps]
    names = people.label_accounts(ch, want)
    show = people.show_people()

    out = []
    for c in clusters:
        terms = c["terms"]
        accounts_est = max([t.get("authors", 0) for t in terms] + [len(per_c_auth[c["id"]])])
        narratives = sorted((t for t in terms if t.get("velocity", 0) > 0 and t["term"] != c["label"]),
                            key=lambda t: -(t.get("velocity", 0) * (1.5 if " " in t["term"] else 1)))[:4]
        out.append({
            "id": c["id"], "label": c["label"], "lift": c["lift"], "velocity": c.get("velocity", 0),
            "mentions": c["mentions"], "accounts": accounts_est,
            "emerging": c.get("velocity", 0) > 1 or (c["lift"] > 4 and c["mentions_baseline_per_window"] < c["mentions"] * .15),
            "keywords": [{"term": t["term"], "lift": t["lift"], "recent": t["recent"]} for t in terms[:10]],
            "narratives": [{"term": t["term"], "velocity": t.get("velocity", 0), "recent": t["recent"]} for t in narratives],
            "influencers": [{"account": names.get(d), "posts": n} for d, n in per_c_auth[c["id"]].most_common(8)],
            "posts": [{"author": names.get(p["did"]), "text": p["text"][:280] if show else "", "interactions": p["n"],
                       "t": p["t"], "link": post_link(p["uri"]) if show else ""}
                      for p in per_c_posts[c["id"]]],
            "series": c.get("series", []),
        })
    flows = Counter()
    for l in base.get("links", []):
        a, b = term2c.get(l["a"]), term2c.get(l["b"])
        if a is not None and b is not None and a != b:
            flows[tuple(sorted((a, b)))] += l["n"]
    for k, v in bridges.items():
        flows[k] += v * 3
    return {
        "generated_at": now, "lang": lang, "posts_per_min": base["posts_per_min"],
        "accounts_active": sum(g["accounts"] for g in out),
        "galaxies": out,
        "flows": [{"a": a, "b": b, "n": n} for (a, b), n in flows.most_common(60)],
    }
