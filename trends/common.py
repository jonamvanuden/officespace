"""Shared bits for the trends listener and dashboard: env file, config file, ClickHouse over HTTP (stdlib only)."""
from __future__ import annotations

import json
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request

ENV_FILE = os.environ.get("TRENDS_ENV_FILE", "/etc/stopslop/trends.env")
STATE_DIR = os.environ.get("TRENDS_STATE_DIR", "/var/lib/stopslop-trends")

DEFAULT_CONFIG = {
    "langs": [],                              # silver filter, [] = all
    "collections": ["app.bsky.feed.post", "app.bsky.feed.repost"],   # what lands in bronze
    "flush_every": 5,                         # seconds
    "ban_terms": [],                          # never counted / hidden from trending
    "extra_stopwords": [],
    "public_people": True,                    # public pages may show handles + public post text
}


def load_env(path: str = ENV_FILE) -> None:
    """KEY=value lines into os.environ (existing env wins). Quotes optional, # comments ok."""
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
                    v = v[1:-1]
                os.environ.setdefault(k.strip(), v)
    except FileNotFoundError:
        pass


def config_path() -> str:
    return os.path.join(STATE_DIR, "config.json")


def status_path() -> str:
    return os.path.join(STATE_DIR, "status.json")


def read_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return default


def write_json_atomic(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(read_json(config_path(), {}))
    return cfg


def clean_config(raw: dict) -> dict:
    """Validate a config coming from the dashboard."""
    def words(v, limit=5000):
        if not isinstance(v, list):
            raise ValueError("expected a list")
        out = sorted({str(x).strip().lower() for x in v if str(x).strip()})
        return [w[:100] for w in out][:limit]

    cfg = load_config()
    if "langs" in raw:
        cfg["langs"] = [l[:8] for l in words(raw["langs"], 50)]
    if "collections" in raw:
        cols = words(raw["collections"], 20)
        bad = [c for c in cols if not all(p.isalnum() for p in c.split("."))]
        if bad or not cols:
            raise ValueError(f"bad collections: {bad or 'empty'}")
        cfg["collections"] = cols
    if "flush_every" in raw:
        cfg["flush_every"] = max(1.0, min(60.0, float(raw["flush_every"])))
    if "ban_terms" in raw:
        cfg["ban_terms"] = words(raw["ban_terms"])
    if "public_people" in raw:
        cfg["public_people"] = bool(raw["public_people"])
    if "extra_stopwords" in raw:
        cfg["extra_stopwords"] = words(raw["extra_stopwords"])
    return cfg


# --------------------------------------------------------------------------- ClickHouse HTTP

class ClickHouseError(RuntimeError):
    pass


def ch_quote(v: str) -> str:
    return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"


def ch_array(values) -> str:
    return "[" + ",".join(ch_quote(v) for v in values) + "]"


class ClickHouse:
    def __init__(self, url=None, user=None, password=None, database=None, timeout=30):
        self.url = (url or os.environ.get("CH_URL", "http://127.0.0.1:8123")).rstrip("/") + "/"
        self.user = user or os.environ.get("CH_USER", "default")
        self.password = password if password is not None else os.environ.get("CH_PASSWORD", "")
        self.database = database or os.environ.get("CH_DATABASE", "bsky")
        self.timeout = timeout

    def _post(self, params: dict, body: bytes) -> bytes:
        params = {"database": self.database, **params}
        req = urllib.request.Request(self.url + "?" + urllib.parse.urlencode(params), data=body, method="POST")
        req.add_header("X-ClickHouse-User", self.user)
        req.add_header("X-ClickHouse-Key", self.password)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            raise ClickHouseError(e.read().decode("utf-8", "replace")[:800]) from None
        except (urllib.error.URLError, OSError) as e:
            raise ClickHouseError(f"cannot reach ClickHouse at {self.url}: {e}") from None

    def query(self, sql: str, **params) -> list[dict]:
        """SELECT with typed params, e.g. query("... WHERE term = {t:String}", t="ai")."""
        p = {f"param_{k}": (ch_array(v) if isinstance(v, (list, tuple)) else v) for k, v in params.items()}
        out = self._post({**p, "default_format": "JSON", "output_format_json_quote_64bit_integers": 0},
                         sql.encode())
        return json.loads(out)["data"] if out.strip() else []

    def execute(self, sql: str) -> None:
        self._post({}, sql.encode())

    def insert(self, table: str, rows: list[dict]) -> None:
        if not rows:
            return
        body = "\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows).encode()
        self._post({"query": f"INSERT INTO {table} FORMAT JSONEachRow",
                    "input_format_skip_unknown_fields": 1,
                    "date_time_input_format": "best_effort"}, body)

    def ping(self) -> bool:
        try:
            self._post({}, b"SELECT 1")
            return True
        except ClickHouseError:
            return False


def migrate(ch: ClickHouse, schema_file: str) -> int:
    """Run every statement in schema.sql (idempotent IF NOT EXISTS)."""
    with open(schema_file, encoding="utf-8") as f:
        sql = "\n".join(l for l in f if not l.lstrip().startswith("--"))
    n = 0
    for stmt in (s.strip() for s in sql.split(";")):
        if stmt:
            ch.execute(stmt)
            n += 1
    return n

