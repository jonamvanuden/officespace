-- Trending terms: share in the last 15 min vs. share in the 6 h before it (gold layer).
-- Tweak the params / lang filter as needed.
WITH
    now()                                   AS t_now,
    t_now - INTERVAL 15 MINUTE              AS r0,
    r0 - INTERVAL 6 HOUR                    AS b0,
    'en'                                    AS want_lang,
    (SELECT sum(n) FROM bsky.gold_posts_minute WHERE bucket >= r0 AND lang = want_lang)              AS recent_posts,
    (SELECT sum(n) FROM bsky.gold_posts_minute WHERE bucket >= b0 AND bucket < r0 AND lang = want_lang) AS base_posts
SELECT
    term,
    sumIf(n, bucket >= r0)                                  AS recent,
    sumIf(n, bucket <  r0)                                  AS base,
    (recent / recent_posts) / ((base + 1) / (base_posts + 1)) AS lift
FROM bsky.gold_term_minute
WHERE bucket >= b0 AND lang = want_lang
GROUP BY term
HAVING recent >= 10
ORDER BY lift DESC
LIMIT 50;
