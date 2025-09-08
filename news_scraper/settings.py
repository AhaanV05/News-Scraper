# Scrapy settings for news_scraper project
from dotenv import load_dotenv, find_dotenv
load_dotenv(find_dotenv())  #


BOT_NAME = "news_scraper"

SPIDER_MODULES = ["news_scraper.spiders"]
NEWSPIDER_MODULE = "news_scraper.spiders"

# Respect robots.txt
ROBOTSTXT_OBEY = False

# Concurrency / politeness (sitemaps are light)
CONCURRENT_REQUESTS = 2
CONCURRENT_REQUESTS_PER_DOMAIN = 2
DOWNLOAD_DELAY = 1.5

# Enable cookies (some WAFs set pass cookies)
COOKIES_ENABLED = True

# Browser-like headers
DEFAULT_REQUEST_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "sec-ch-ua": "\"Chromium\";v=\"124\", \"Not=A?Brand\";v=\"99\"",
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": "\"Windows\"",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/124.0.0.0 Safari/537.36",
}

# Downloader Middlewares
DOWNLOADER_MIDDLEWARES = {
    "scrapy.downloadermiddlewares.useragent.UserAgentMiddleware": 400,
    # keep rotating UA OFF for sitemaps
    # "scrapy_user_agents.middlewares.RandomUserAgentMiddleware": 400,
}

# --- Playwright: use real Chromium fingerprint for requests that opt in ---
# Use Playwright handler (ONLY for requests with meta={"playwright": True})
DOWNLOAD_HANDLERS = {
    "http": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
    "https": "scrapy_playwright.handler.ScrapyPlaywrightDownloadHandler",
}
# Scrapy 2.13 already uses asyncio reactor, but be explicit:
TWISTED_REACTOR = "twisted.internet.asyncioreactor.AsyncioSelectorReactor"

# Playwright defaults (safe for XML pages)
PLAYWRIGHT_BROWSER_TYPE = "chromium"
PLAYWRIGHT_LAUNCH_OPTIONS = {"headless": True}
# We’ll disable JS per request (via meta), so no global context here.

# Retries for soft blocks
RETRY_ENABLED = True
RETRY_TIMES = 4
RETRY_HTTP_CODES = [403, 429, 500, 502, 503, 504]
HTTPERROR_ALLOWED_CODES = [429]  # don't allow 403

# Item Pipelines
ITEM_PIPELINES = {
    "news_scraper.pipelines.NewsScraperPipeline": 300,
}

# AutoThrottle
AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_START_DELAY = 0.5
AUTOTHROTTLE_MAX_DELAY = 5
AUTOTHROTTLE_TARGET_CONCURRENCY = 1.0
AUTOTHROTTLE_DEBUG = False

DOWNLOAD_TIMEOUT = 20
FEED_EXPORT_ENCODING = "utf-8"

# ---- Option C: Residential proxy (set once; can also be set via env) ----
# Example: "http://user:pass@res-proxy-host:port"
PROXY_URL = ""  # leave empty if not using a proxy

# If you prefer env vars, you can leave PROXY_URL empty and set:
#   setx NEWS_SCRAPER_PROXY "http://user:pass@host:port"  (Windows, once)
# and we’ll read it in the spider.


# Enable HTTP cache
HTTPCACHE_ENABLED = True
HTTPCACHE_EXPIRATION_SECS = 60 * 60 * 24 * 7   # 1 week
HTTPCACHE_DIR = "httpcache"
HTTPCACHE_IGNORE_HTTP_CODES = [403, 429, 500, 502, 503, 504]
HTTPCACHE_STORAGE = "scrapy.extensions.httpcache.FilesystemCacheStorage"

