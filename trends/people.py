"""Account handles for public views: silver_handles first, then Bluesky's public profile API (cached back)."""
from __future__ import annotations

import hashlib
import json
import threading
import time
import urllib.parse
import urllib.request

import common

PROFILE_API = "https://public.api.bsky.app/xrpc/app.bsky.actor.getProfiles"
_mem: dict[str, str] = {}
_lock = threading.Lock()


def anon(did: str) -> str:
    return "acct-" + hashlib.sha1(did.encode()).hexdigest()[:6]


def handles(ch: common.ClickHouse, dids: list[str], lookup_budget: int = 75) -> dict[str, str]:
    """did -> handle. Unknown handles fall back to an anonymous id. Never raises."""
    dids = [d for d in dict.fromkeys(dids) if d.startswith("did:")]
    out: dict[str, str] = {}
    with _lock:
        for d in dids:
            if d in _mem:
                out[d] = _mem[d]
    missing = [d for d in dids if d not in out]
    if missing:
        try:
            for r in ch.query("SELECT did, argMax(handle, time_us) AS handle FROM silver_handles "
                              "WHERE did IN {d:Array(String)} GROUP BY did", d=missing):
                out[r["did"]] = r["handle"]
        except common.ClickHouseError:
            pass
    missing = [d for d in dids if d not in out][:lookup_budget]
    fetched = []
    for i in range(0, len(missing), 25):
        chunk = missing[i:i + 25]
        try:
            q = urllib.parse.urlencode([("actors", d) for d in chunk])
            req = urllib.request.Request(f"{PROFILE_API}?{q}", headers={"User-Agent": "stopslop-trends/1"})
            with urllib.request.urlopen(req, timeout=4) as r:
                for p in json.load(r).get("profiles", []):
                    if p.get("did") and p.get("handle") and p["handle"] != "handle.invalid":
                        out[p["did"]] = p["handle"]
                        fetched.append({"did": p["did"], "handle": p["handle"], "time_us": int(time.time() * 1e6)})
        except Exception:
            break
    if fetched:
        try:
            ch.insert("silver_handles", fetched)
        except common.ClickHouseError:
            pass
    with _lock:
        _mem.update(out)
        if len(_mem) > 200_000:
            _mem.clear()
    return {d: out.get(d) or anon(d) for d in dids}


def show_people() -> bool:
    return bool(common.load_config().get("public_people", True))


def label_accounts(ch: common.ClickHouse, dids: list[str]) -> dict[str, str]:
    """Handles if public pages may show people, else stable anonymous ids."""
    if show_people():
        return handles(ch, dids)
    return {d: anon(d) for d in dids}
