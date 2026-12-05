-- Bluesky Jetstream -> ClickHouse, medallion layout
--   bronze : every raw Jetstream event, untouched JSON (replayable source of truth)
--   silver : cleaned, deduped posts with extracted terms (written by the listener)
--   gold   : per-minute term / post counts, maintained by materialized views
-- Applied on every deploy by `listener.py --migrate` (all statements are IF NOT EXISTS).
-- The database itself is created by deploy/setup-trends.sh.

-- ============================================================ BRONZE
CREATE TABLE IF NOT EXISTS bsky.bronze_events
(
    time_us     UInt64,
    kind        LowCardinality(String),            -- commit / identity / account
    did         String,
    collection  LowCardinality(String),
    operation   LowCardinality(String),
    raw         String CODEC(ZSTD(3)),             -- full event JSON
    ingested_at DateTime64(3) DEFAULT now64(3),
    event_time  DateTime64(6) MATERIALIZED fromUnixTimestamp64Micro(toInt64(time_us))
)
ENGINE = MergeTree
PARTITION BY toYYYYMMDD(event_time)
ORDER BY (kind, collection, time_us)
TTL toDateTime(event_time) + INTERVAL 14 DAY DELETE;

-- ============================================================ SILVER
CREATE TABLE IF NOT EXISTS bsky.silver_posts
(
    uri         String,                            -- at://did/app.bsky.feed.post/rkey
    did         String,
    rkey        String,
    time_us     UInt64,
    event_time  DateTime64(6) DEFAULT fromUnixTimestamp64Micro(toInt64(time_us)),
    created_at  Nullable(DateTime64(3)),
    lang        LowCardinality(String),            -- first declared lang or '?'
    langs       Array(LowCardinality(String)),
    text        String CODEC(ZSTD(3)),
    is_reply    UInt8,
    has_embed   UInt8,
    hashtags    Array(String),
    terms       Array(String)                      -- unigrams + bigrams + #tags, once per post
)
ENGINE = ReplacingMergeTree(time_us)               -- replays on reconnect collapse by uri
PARTITION BY toYYYYMMDD(event_time)
ORDER BY (uri)
TTL toDateTime(event_time) + INTERVAL 90 DAY DELETE;

-- ============================================================ GOLD
CREATE TABLE IF NOT EXISTS bsky.gold_term_minute
(
    bucket  DateTime,                              -- minute
    lang    LowCardinality(String),
    term    String,
    n       UInt64
)
ENGINE = SummingMergeTree(n)
PARTITION BY toYYYYMM(bucket)
ORDER BY (lang, term, bucket)
TTL bucket + INTERVAL 365 DAY DELETE;

CREATE MATERIALIZED VIEW IF NOT EXISTS bsky.mv_gold_term_minute TO bsky.gold_term_minute AS
SELECT toStartOfMinute(event_time) AS bucket, lang, arrayJoin(terms) AS term, toUInt64(1) AS n
FROM bsky.silver_posts;

CREATE TABLE IF NOT EXISTS bsky.gold_posts_minute
(
    bucket DateTime,
    lang   LowCardinality(String),
    n      UInt64
)
ENGINE = SummingMergeTree(n)
PARTITION BY toYYYYMM(bucket)
ORDER BY (lang, bucket);

CREATE MATERIALIZED VIEW IF NOT EXISTS bsky.mv_gold_posts_minute TO bsky.gold_posts_minute AS
SELECT toStartOfMinute(event_time) AS bucket, lang, toUInt64(1) AS n
FROM bsky.silver_posts;

-- Hourly rollup for long baselines (cheap to scan months)
CREATE TABLE IF NOT EXISTS bsky.gold_term_hour
(
    bucket DateTime, lang LowCardinality(String), term String, n UInt64
)
ENGINE = SummingMergeTree(n)
PARTITION BY toYYYYMM(bucket)
ORDER BY (lang, term, bucket);

CREATE MATERIALIZED VIEW IF NOT EXISTS bsky.mv_gold_term_hour TO bsky.gold_term_hour AS
SELECT toStartOfHour(event_time) AS bucket, lang, arrayJoin(terms) AS term, toUInt64(1) AS n
FROM bsky.silver_posts;

-- ============================================================ SILVER: story graph, accounts, deletions
ALTER TABLE bsky.silver_posts ADD COLUMN IF NOT EXISTS reply_parent String DEFAULT '';
ALTER TABLE bsky.silver_posts ADD COLUMN IF NOT EXISTS reply_root   String DEFAULT '';
ALTER TABLE bsky.silver_posts ADD COLUMN IF NOT EXISTS quote_uri    String DEFAULT '';
ALTER TABLE bsky.silver_posts ADD INDEX IF NOT EXISTS ix_reply_root reply_root TYPE bloom_filter(0.01) GRANULARITY 4;
ALTER TABLE bsky.silver_posts ADD INDEX IF NOT EXISTS ix_quote_uri  quote_uri  TYPE bloom_filter(0.01) GRANULARITY 4;
ALTER TABLE bsky.silver_posts ADD INDEX IF NOT EXISTS ix_did        did        TYPE bloom_filter(0.01) GRANULARITY 4;

CREATE TABLE IF NOT EXISTS bsky.silver_reposts
(
    uri         String,
    did         String,
    subject_uri String,
    time_us     UInt64,
    event_time  DateTime64(6) DEFAULT fromUnixTimestamp64Micro(toInt64(time_us))
)
ENGINE = ReplacingMergeTree(time_us)
PARTITION BY toYYYYMMDD(event_time)
ORDER BY (subject_uri, uri)
TTL toDateTime(event_time) + INTERVAL 30 DAY DELETE;

-- deleted posts are hidden from every public view
CREATE TABLE IF NOT EXISTS bsky.silver_deletes
(
    uri     String,
    time_us UInt64
)
ENGINE = ReplacingMergeTree(time_us)
ORDER BY uri
TTL toDateTime(intDiv(time_us, 1000000)) + INTERVAL 120 DAY DELETE;

-- did -> handle, from Jetstream identity events and public profile lookups
CREATE TABLE IF NOT EXISTS bsky.silver_handles
(
    did     String,
    handle  String,
    time_us UInt64
)
ENGINE = ReplacingMergeTree(time_us)
ORDER BY did;
