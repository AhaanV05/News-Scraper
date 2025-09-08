# news_scraper/pipelines.py
from itemadapter import ItemAdapter
import os
import psycopg2
import hashlib
from datetime import datetime, timezone
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode

from dotenv import load_dotenv, find_dotenv
load_dotenv(find_dotenv())

# =========================
# Helpers
# =========================
def _canon_url(u: str) -> str:
    """Normalize host and strip tracking params so the same story maps to one URL."""
    p = urlparse(u)
    scheme = (p.scheme or "https").lower()
    host = p.netloc.lower()

    # Normalize moneycontrol host variants
    if host.endswith("moneycontrol.com"):
        host = "www.moneycontrol.com"

    # Drop tracking / noisy params
    keep = []
    for k, v in parse_qsl(p.query, keep_blank_values=False):
        kl = k.lower()
        if kl.startswith("utm_") or kl in {"cid", "ref"}:
            continue
        keep.append((k, v))
    query = urlencode(sorted(keep))

    path = p.path.rstrip("/")
    return urlunparse((scheme, host, path, "", query, ""))


def _parse_ts(ts_raw):
    """Return aware datetime (UTC) from ISO8601; fallback to now() if missing/bad."""
    if not ts_raw:
        return datetime.now(timezone.utc)
    s = ts_raw.strip()
    # Handle trailing Z
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)


# =========================
# Pipeline
# =========================
class NewsScraperPipeline:
    """
    Modes:
      - daily: ONLY insert new rows; never update existing ones (ON CONFLICT DO NOTHING).
               Also prefetch current-month URLs (IST window) to skip duplicates quickly.
      - backfill: insert-only as well (safe for empty DB). If you ever want to refresh
                  existing rows during backfill, flip to the prepared UPSERT below.
    """

    def __init__(self, mode="daily", commit_every=1):
        self.mode = mode
        self._existing_month_urls = set()
        self._commit_every = max(1, int(commit_every))
        self._since_commit = 0

    @classmethod
    def from_crawler(cls, crawler):
        # mode is reliably available on the spider in open_spider; we just construct now.
        return cls()

    # ---------- lifecycle ----------
    def open_spider(self, spider):
        # Read mode from spider (set in spider __init__(mode="daily", ...))
        self.mode = getattr(spider, "mode", "daily")

        self.conn = psycopg2.connect(
            dbname=os.environ.get("DB_NAME"),
            user=os.environ.get("DB_USER"),
            password=os.environ.get("DB_PASSWORD"),
            host=os.environ.get("DB_HOST"),
            port=os.environ.get("DB_PORT", "5432"),
        )
        self.cur = self.conn.cursor()

        # Cache URLs already present for the current month (IST), only for daily mode
        if self.mode == "daily":
            self.cur.execute("""
                WITH bounds AS (
                  SELECT
                    date_trunc('month', now() AT TIME ZONE 'Asia/Kolkata') AS mstart_ist,
                    date_trunc('month', now() AT TIME ZONE 'Asia/Kolkata') + interval '1 month' AS mend_ist
                )
                SELECT url
                FROM raw_news, bounds
                WHERE timestamp AT TIME ZONE 'Asia/Kolkata' >= mstart_ist
                  AND timestamp AT TIME ZONE 'Asia/Kolkata' <  mend_ist
            """)
            self._existing_month_urls = {row[0] for row in self.cur.fetchall()}

        # Prepared SQLs
        self._sql_insert_only = """
            INSERT INTO raw_news (news_id, source, url, ticker, sectors, headline, timestamp)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (url) DO NOTHING
        """

        # Optional (use for backfill if you ever want updates):
        self._sql_upsert = """
            INSERT INTO raw_news (news_id, source, url, ticker, sectors, headline, timestamp)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (url) DO UPDATE SET
                headline  = EXCLUDED.headline,
                timestamp = GREATEST(raw_news.timestamp, EXCLUDED.timestamp),
                ticker    = CASE
                              WHEN EXCLUDED.ticker IS NOT NULL AND array_length(EXCLUDED.ticker, 1) IS NOT NULL
                              THEN EXCLUDED.ticker ELSE raw_news.ticker END,
                sectors   = CASE
                              WHEN EXCLUDED.sectors IS NOT NULL AND array_length(EXCLUDED.sectors, 1) IS NOT NULL
                              THEN EXCLUDED.sectors ELSE raw_news.sectors END
        """

    def close_spider(self, spider):
        if hasattr(self, "conn"):
            try:
                self.conn.commit()
            finally:
                if hasattr(self, "cur"):
                    self.cur.close()
                self.conn.close()

    # ---------- per item ----------
    def process_item(self, item, spider):
        # 1) Canonicalize URL before hashing/inserting
        url = _canon_url(item["url"])

        # 2) Stable id from canonical URL
        news_id = hashlib.md5(url.encode("utf-8")).hexdigest()
        item["news_id"] = news_id

        # 3) Robust timestamp parsing
        ts_dt = _parse_ts(item.get("timestamp"))

        # 4) Arrays: default to empty list if None
        tickers = item.get("ticker") or []
        sectors = item.get("sectors") or []

        # 5) Skip duplicates early during daily runs (fast path)
        if self.mode == "daily" and url in self._existing_month_urls:
            return item  # already have it for this month

        # 6) Choose SQL strategy
        if self.mode == "daily":
            sql = self._sql_insert_only
        else:
            # Keep backfill insert-only (safe for empty DB).
            # If you ever want to refresh existing rows during backfill, flip to:
            # sql = self._sql_upsert
            sql = self._sql_insert_only

        # 7) Execute
        self.cur.execute(
            sql,
            (
                news_id,
                item["source"],
                url,
                tickers,     # TEXT[]
                sectors,     # TEXT[]
                item["headline"],
                ts_dt,       # TIMESTAMPTZ
            ),
        )

        # 8) Update cache & commit periodically
        if self.mode == "daily":
            self._existing_month_urls.add(url)

        self._since_commit += 1
        if self._since_commit >= self._commit_every:
            self.conn.commit()
            self._since_commit = 0

        return item