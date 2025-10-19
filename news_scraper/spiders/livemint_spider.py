import os
import re
import datetime
import scrapy
from urllib.parse import urlparse, unquote

from news_scraper.items import NewsScraperItem
from news_scraper.ticker_map import NIFTY_100, TICKER_TO_SECTORS


class LivemintSpider(scrapy.Spider):
    name = "livemint"
    allowed_domains = ["livemint.com", "www.livemint.com", "m.livemint.com"]

    handle_httpstatus_list = [404]

    # Only the 2 rolling daily sitemaps
    LM_NEWS_SITEMAPS = {
        "today": "https://www.livemint.com/sitemap/today.xml",
        "yesterday": "https://www.livemint.com/sitemap/yesterday.xml",
    }

    WORD_RE = re.compile(r"[A-Za-z0-9&+.']+")
    CORP_SUFFIXES = {
        "ltd", "limited", "private", "pvt", "plc", "co", "company",
        "corp", "corporation", "inc", "llp", "llc", "nv", "sa"
    }

    SECTOR_TRIGGERS = {
        "fmcg": ["fmcg"],
        "gst": ["gst"],
        "aviation": ["aviation"],
        "insurance": ["insurance"],
        "banks": ["bank", "banks", "banking"],
        "healthcare": ["healthcare", "health-care", "health"],
        "pharma": ["pharma", "pharmaceutical", "pharmaceuticals"],
        "textiles": ["textile", "textiles"],
        "jewellery": ["jewellery", "jewelry"],
        "autos": ["auto", "autos", "automobile", "automobiles", "automotive"],
        "cement": ["cement"],
        "defence": ["defence"],
        "it": [],
        "nbfc": ["nbfc", "nbfcs"],
    }

    def _tok(self, s: str):
        return [w.lower() for w in self.WORD_RE.findall(s or "")]

    @staticmethod
    def _strip_trailing_punct(tok: str) -> str:
        t = tok.rstrip(".")
        return "" if t == "'" else t

    def _norm_tokens(self, toks):
        return [t for t in (self._strip_trailing_punct(x) for x in toks) if t]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Exclude obvious non-business sections
        self.exclude_patterns = re.compile(
            r"/sports/|/photos/|/videos/|/opinion/|/science/|/technology/|/education/|/auto-news/|/entertainment/",
            re.IGNORECASE,
        )

        # Keep business-relevant sections
        self.include_patterns = re.compile(
            r"^https?://(www\.)?livemint\.com/market/"
            r"|^https?://(www\.)?livemint\.com/companies/"
            r"|^https?://(www\.)?livemint\.com/industry/"
            r"|^https?://(www\.)?livemint\.com/economy/"
            r"|^https?://(www\.)?livemint\.com/budget/",
            re.IGNORECASE,
        )

        self.xml_headers = {"Accept": "application/xml,text/xml;q=0.9,*/*;q=0.8"}
        self.proxy_url = os.environ.get("NEWS_SCRAPER_PROXY", "")
        self.ticker_patterns = self._build_ticker_patterns()

    # ----------------------- Pattern building -----------------------

    def _clean_alias(self, alias: str) -> str:
        s = alias.lower()
        s = s.replace("’", "'")
        s = re.sub(r"\bdr\.\b", "dr", s)
        s = re.sub(r"\bdivi'?s\b", "divis", s)
        s = re.sub(r"\s*&\s*", "&", s)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def _strip_corp_suffix(self, toks):
        j = len(toks)
        while j > 0 and toks[j - 1] in self.CORP_SUFFIXES:
            j -= 1
        return toks[:j] if j else toks

    def _alias_to_seqs(self, alias: str):
        alias_clean = self._clean_alias(alias)
        toks = self._norm_tokens(self._tok(alias_clean))
        if not toks:
            return []
        ampersand_seqs = []
        if "&" in toks:
            without_amp = [t for t in toks if t != "&"]
            if without_amp:
                ampersand_seqs.append(without_amp)
        base = self._strip_corp_suffix(toks)
        seqs = []
        if len(base) >= 2:
            seqs.append(base)
            if len(base) >= 3:
                seqs.append(base[:2])
        for s in ampersand_seqs:
            if len(s) >= 2:
                seqs.append(s)
                if len(s) >= 3:
                    seqs.append(s[:2])
        if alias.isupper() and 2 <= len(alias) <= 6:
            seqs.append([alias.lower()])
        return seqs

    def _build_ticker_patterns(self):
        patterns = {}
        for ticker, aliases in NIFTY_100.items():
            seqs = []
            if ticker == "LT":
                seqs += [["l&t"], ["larsen", "toubro"]]
            elif ticker == "M&M":
                seqs += [["m&m"], ["mahindra", "&", "mahindra"], ["mahindra", "mahindra"]]
            elif ticker == "LICI":
                seqs += [["lic"], ["life", "insurance", "corporation"], ["life", "insurance", "corp"]]
            else:
                for a in aliases:
                    seqs += self._alias_to_seqs(a)
            uniq, seen = [], set()
            for s in seqs:
                if s:
                    k = tuple(s)
                    if k not in seen:
                        seen.add(k)
                        uniq.append(s)
            patterns[ticker] = uniq
        return patterns

    # ----------------------- Entry -----------------------

    def start_requests(self):
        """Fetch 'today' + 'yesterday' rolling news sitemaps."""
        base_meta = {"playwright": False}
        if self.proxy_url:
            base_meta["proxy"] = self.proxy_url

        for url in self.LM_NEWS_SITEMAPS.values():
            yield scrapy.Request(
                url,
                callback=self.parse_sitemap,
                headers=self.xml_headers,
                meta=base_meta,
            )

    # ----------------------- Helpers -----------------------

    def slug_to_title(self, url: str) -> str:
        path = unquote(urlparse(url).path).rstrip("/")
        slug = path.split("/")[-1]
        slug = re.sub(r"\.(?:html?)$", "", slug, flags=re.IGNORECASE)
        slug = re.sub(r"-(?:article-)?\d{4,}$", "", slug, flags=re.IGNORECASE)
        slug = re.sub(r"[-_]+", " ", slug).strip()
        slug = re.sub(r"\s{2,}", " ", slug)
        return slug.title() if slug else url

    def is_relevant(self, url: str) -> bool:
        return not self.exclude_patterns.search(url) and bool(self.include_patterns.search(url))

    # ----------------------- Parsing -----------------------

    def parse_sitemap(self, response):
        if response.status == 404:
            self.logger.debug(f"Mint sitemap missing: {response.url}")
            return
        if response.status != 200:
            self.logger.warning(f"Sitemap {response.url} -> HTTP {response.status}")
            return

        urls = response.xpath("//*[local-name()='url']/*[local-name()='loc']/text()").getall()
        dates = response.xpath("//*[local-name()='url']/*[local-name()='lastmod']/text()").getall()
        titles = response.xpath("//*[local-name()='url']/*[local-name()='news']/*[local-name()='news']/*[local-name()='title']/text()").getall()
        if not titles:
            titles = response.xpath("//*[local-name()='title']/text()").getall()

        self.logger.info(f"🧭 Found {len(urls)} URLs from sitemap {response.url}")

        for idx, url in enumerate(urls):
            if not self.is_relevant(url):
                continue

            lastmod = dates[idx] if idx < len(dates) else None
            title = titles[idx] if idx < len(titles) and titles[idx] else self.slug_to_title(url)
            title = (title or "").strip()

            tickers = self.resolve_ticker(title)
            if tickers:
                sectors = set()
                for tkr in tickers:
                    sectors.update(TICKER_TO_SECTORS.get(tkr, []))
                sectors_final = sorted(sectors)
            else:
                toks = self._norm_tokens(self._tok(title))
                toks_set = set(toks)
                sectors_final = self._sector_fallback_tags(title, toks_set)
                if not sectors_final:
                    continue

            item = NewsScraperItem()
            item["source"] = "livemint"
            item["url"] = url
            item["headline"] = title
            item["timestamp"] = lastmod
            item["ticker"] = tickers
            item["sectors"] = sectors_final
            yield item

    # ----------------------- Fallback Sector Logic -----------------------

    def _has_seq(self, toks, seq):
        if not seq:
            return False
        if len(seq) == 1:
            return seq[0] in toks
        n, m = len(self._toks_list), len(seq)
        for i in range(n - m + 1):
            if self._toks_list[i:i+m] == seq:
                return True
        return False

    def resolve_ticker(self, headline: str):
        if not headline:
            return None
        toks = self._norm_tokens(self._tok(headline))
        if not toks:
            return None
        self._toks_list = toks
        tokset = set(toks)
        hits = []
        for ticker, seqs in self.ticker_patterns.items():
            for seq in seqs:
                if len(seq) == 1 and seq[0] in tokset:
                    hits.append(ticker)
                    break
                elif self._has_seq(tokset, seq):
                    hits.append(ticker)
                    break
        return sorted(set(hits)) or None

    def _has_it_trigger(self, title: str, toks_set):
        if re.search(r"(?<![A-Za-z])IT(?![A-Za-z])", title):
            return True
        lower = title.lower()
        for phrase in [
            "information technology",
            "nifty it",
            "it sector",
            "it stocks",
            "it index",
            "software services",
            "software",
        ]:
            if phrase in lower:
                return True
        return False

    def _has_banks_trigger(self, title: str, toks_set):
        lower = title.lower()
        if re.search(r"\bbanks?\s+on\b", lower):
            return False
        if re.search(r"\bnifty\s+bank\b|\bbank\s+nifty\b|\bbanking\b", lower):
            return True
        if ("bank" in toks_set) or ("banks" in toks_set):
            ctx = {"sector", "stocks", "index", "nifty", "psu", "private",
                   "lender", "lenders", "loan", "loans", "credit",
                   "rbi", "banking", "nbfc"}
            if any(c in toks_set for c in ctx):
                return True
        return False

    def _sector_fallback_tags(self, title: str, toks_set):
        found = set()
        for key, variants in self.SECTOR_TRIGGERS.items():
            if key == "it" and self._has_it_trigger(title, toks_set):
                found.add("information-technology")
                continue
            if key == "banks" and self._has_banks_trigger(title, toks_set):
                found.add("banks")
                continue
            if any(v in toks_set for v in variants):
                found.add("autos" if key == "autos" else key)
        return sorted(found)
