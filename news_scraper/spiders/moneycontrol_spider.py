import os
import re
import datetime
import scrapy
from urllib.parse import urlparse, unquote

from news_scraper.items import NewsScraperItem
from news_scraper.ticker_map import NIFTY_100, TICKER_TO_SECTORS


class MoneycontrolSpider(scrapy.Spider):
    name = "moneycontrol"
    allowed_domains = ["moneycontrol.com", "www.moneycontrol.com", "m.moneycontrol.com"]
    
    # Keep acronyms (&, +) and periods (we'll strip trailing '.' in a normalizer)
    WORD_RE = re.compile(r"[A-Za-z0-9&+.']+")

    # Corporate suffixes we strip from the *end* of aliases
    CORP_SUFFIXES = {
        "ltd", "limited", "private", "pvt", "plc", "co", "company",
        "corp", "corporation", "inc", "llp", "llc", "nv", "sa"
    }

    # Sector fallback triggers (title must contain at least one AND no tickers found)
    # NOTE: 'it' and 'banks' are handled by dedicated helpers for precision.
    SECTOR_TRIGGERS = {
        "fmcg": ["fmcg"],
        "gst": ["gst"],
        "aviation": ["aviation"],
        "insurance": ["insurance"],
        "banks": ["bank", "banks", "banking"],  # handled by _has_banks_trigger (context + verb guard)
        "healthcare": ["healthcare", "health-care", "health"],
        "pharma": ["pharma", "pharmaceutical", "pharmaceuticals"],
        "textiles": ["textile", "textiles"],
        "jewellery": ["jewellery", "jewelry"],
        "autos": ["auto", "autos", "automobile", "automobiles", "automotive"],
        "cement": ["cement"],
        "defence": ["defence"], 
        # IT is special; list kept empty; detection via _has_it_trigger (no generic 'tech/technology').
        "it": [],
        "nbfc": ["nbfc", "nbfcs"],
    }

    def _tok(self, s: str):
        """Lowercase tokenization; keep &, +; strip stray punctuation later."""
        return [w.lower() for w in self.WORD_RE.findall(s or "")]

    @staticmethod
    def _strip_trailing_punct(tok: str) -> str:
        # remove trailing periods or stray apostrophe remnants
        t = tok.rstrip(".")
        if t == "'":
            return ""
        return t

    def _norm_tokens(self, toks):
        out = []
        for t in toks:
            t = self._strip_trailing_punct(t)
            if t:
                out.append(t)
        return out

    def __init__(self, mode="daily", years=0, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.mode = mode
        self.years = int(years)

        # Exclude obvious non-business sections up front by URL
        self.exclude_patterns = re.compile(
            r"/sports/|/entertainment/|/books/|/education/|/automobile/",
            re.IGNORECASE,
        )

        # Keep broadly relevant sections (removed /news/india/ per request)
        self.include_patterns = re.compile(
            r"^https?://(www\.)?moneycontrol\.com/news/business/"
            r"|^https?://(www\.)?moneycontrol\.com/budget/"
            r"|^https?://(www\.)?moneycontrol\.com/news/mc-explains/"
            r"|^https?://(www\.)?moneycontrol\.com/news/world/.*(tariff|trade|economy|sanctions|finance|market)"
            r"|^https?://(www\.)?moneycontrol\.com/technology/.*(AI|fintech|regulation|market|RBI)",
            re.IGNORECASE,
        )

        # Explicit Accept for XML (Playwright will still supply full browser headers)
        self.xml_headers = {"Accept": "application/xml,text/xml;q=0.9,*/*;q=0.8"}

        # Stable desktop UA for the Playwright context
        self.chrome_ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )

        self.proxy_url = os.environ.get("NEWS_SCRAPER_PROXY", "") or ""

        # -------- Build robust, phrase-first ticker patterns (no unsafe single tokens) --------
        self.ticker_patterns = self._build_ticker_patterns()

    # ----------------------- Pattern building -----------------------

    def _clean_alias(self, alias: str) -> str:
        """
        Normalize alias strings so tokens match headlines reliably.
        Examples:
          "Dr. Reddy's Laboratories" -> "dr reddy laboratories"
          "Divi's Laboratories"      -> "divis laboratories"
        """
        s = alias.lower()
        s = s.replace("’", "'")
        s = re.sub(r"\bdr\.\b", "dr", s)
        s = re.sub(r"\bdivi'?s\b", "divis", s)
        s = re.sub(r"\s*&\s*", "&", s)  # keep & tight for M&M / L&T style
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def _strip_corp_suffix(self, toks):
        j = len(toks)
        while j > 0 and toks[j - 1] in self.CORP_SUFFIXES:
            j -= 1
        return toks[:j] if j else toks

    def _alias_to_seqs(self, alias: str):
        """
        Turn an alias into safe contiguous token sequences (phrase-first):
         - Canonical tokens (without trailing corp suffix)
         - A shorter 2-token head if len>=3 (e.g., "dr reddy")
         - Acronyms/tickers (single token) when alias is pure uppercase (2..6)
         - Special handling for M&M and L&T
        """
        alias_clean = self._clean_alias(alias)
        toks_raw = self._tok(alias_clean)
        toks = self._norm_tokens(toks_raw)
        if not toks:
            return []

        # Special-case ampersand constructs: allow both with '&' and without it
        ampersand_seqs = []
        if "&" in toks:
            # e.g., ["mahindra","&","mahindra"] -> ["mahindra","&","mahindra"] and ["mahindra","mahindra"]
            without_amp = [t for t in toks if t != "&"]
            if without_amp:
                ampersand_seqs.append(without_amp)

        # Strip trailing corp suffixes (ltd/limited/etc)
        base = self._strip_corp_suffix(toks)

        seqs = []
        if len(base) >= 2:
            seqs.append(base)
            # Add 2-token head for long names (helps "dr reddy", "varun beverages", "godrej consumer")
            if len(base) >= 3:
                seqs.append(base[:2])

        # Keep ampersand variants (if applicable)
        for s in ampersand_seqs:
            if len(s) >= 2:
                seqs.append(s)
                if len(s) >= 3:
                    seqs.append(s[:2])

        # Acronyms / uppercase short aliases -> single token (safe)
        # Example aliases inside NIFTY_100: TCS, ITC, IOC, HUL, PNB, SBI, IHCL, DRL, RIL, APSEZ, AEL, AESL, DMART, etc.
        if alias.isupper() and 2 <= len(alias) <= 6:
            seqs.append([alias.lower()])

        return seqs

    def _build_ticker_patterns(self):
        patterns = {}
        for ticker, aliases in NIFTY_100.items():
            seqs = []

            # --- special hard-coded safe variants ---
            if ticker == "LT":
                seqs += [["l&t"], ["larsen", "toubro"]]
            if ticker == "M&M":
                seqs += [["m&m"], ["mahindra", "&", "mahindra"], ["mahindra", "mahindra"]]

            # --- LIC special case: ONLY 3-word phrase or 1-word acronym ---
            # Do not rely on 2-word "life insurance" (too broad), and don't
            # generate other default alias variants for LIC.
            if ticker == "LICI":
                seqs += [
                    ["lic"],                                   # 1-word acronym
                    ["life", "insurance", "corporation"],      # 3-word phrase
                    ["life", "insurance", "corp"],             # common abbreviation
                ]
                # de-duplicate and store, then continue to next ticker
                uniq, seen = [], set()
                for s in seqs:
                    if not s:
                        continue
                    key = tuple(s)
                    if key not in seen:
                        seen.add(key)
                        uniq.append(s)
                patterns[ticker] = uniq
                continue

            # --- default alias processing for all other tickers ---
            for a in aliases:
                seqs += self._alias_to_seqs(a)

            # de-duplicate
            uniq, seen = [], set()
            for s in seqs:
                if not s:
                    continue
                key = tuple(s)
                if key not in seen:
                    seen.add(key)
                    uniq.append(s)

            patterns[ticker] = uniq

        return patterns


    # ----------------------- URL filters & plumbing -----------------------

    def slug_to_title(self, url: str) -> str:
        path = unquote(urlparse(url).path).rstrip("/")
        slug = path.split("/")[-1]
        slug = re.sub(r"\.(?:html?)$", "", slug, flags=re.IGNORECASE)
        slug = re.sub(r"-(?:article-)?\d{4,}$", "", slug, flags=re.IGNORECASE)
        slug = re.sub(r"[-_]+", " ", slug).strip()
        slug = re.sub(r"\s{2,}", " ", slug)
        return slug.title() if slug else url

    def is_relevant(self, url: str) -> bool:
        if self.exclude_patterns.search(url):
            return False
        return bool(self.include_patterns.search(url))

    # ----------------------- Entry -----------------------

    async def start(self):
        now = datetime.datetime.now()
        year, month, day = now.year, now.month, now.day

        base_meta = {
            "playwright": True,
            "playwright_context_kwargs": {
                "user_agent": self.chrome_ua,
                "java_script_enabled": False,
            },
        }
        if self.proxy_url:
            base_meta["proxy"] = self.proxy_url

        if self.mode == "backfill":
            cutoff_year = year - self.years + 1
            for y in range(cutoff_year, year + 1):
                for m in range(1, 13):
                    if y == year and m > month:
                        break
                    url = f"https://www.moneycontrol.com/news/sitemap/sitemap-post-{y}-{m:02d}.xml"
                    yield scrapy.Request(url, callback=self.parse_sitemap, headers=self.xml_headers, meta=base_meta)
        else:
            # 1) First day: also fetch previous month once
            if day == 1:
                prev_year, prev_month = (year - 1, 12) if month == 1 else (year, month - 1)
                prev_url = f"https://www.moneycontrol.com/news/sitemap/sitemap-post-{prev_year}-{prev_month:02d}.xml"
                yield scrapy.Request(prev_url, callback=self.parse_sitemap, headers=self.xml_headers, meta=base_meta)

            # 2) Always fetch current month
            curr_url = f"https://www.moneycontrol.com/news/sitemap/sitemap-post-{year}-{month:02d}.xml"
            yield scrapy.Request(curr_url, callback=self.parse_sitemap, headers=self.xml_headers, meta=base_meta)

    # ----------------------- Ticker resolver -----------------------

    def _has_seq(self, toks, seq):
        if not seq:
            return False
        if len(seq) == 1:
            return seq[0] in toks  # toks is a set in resolver
        n, m = len(self._toks_list), len(seq)
        for i in range(n - m + 1):
            if self._toks_list[i:i+m] == seq:
                return True
        return False

    def resolve_ticker(self, headline: str):
        """
        Phrase-first resolver:
          - exact acronyms/tickers (single tokens) allowed (e.g., TCS/HUL/IOC/PNB/SBI/IHCL/DRL/RIL/APSEZ/AEL/AESL/DMART)
          - multi-word phrases (contiguous) from aliases (corp suffixes removed)
          - NO generic single-token matching (prevents 'Punjab'->PNB, 'Godrej' drift, etc.)
        """
        if not headline:
            return None

        # normalized headline tokens (list + set)
        toks = self._norm_tokens(self._tok(headline))
        if not toks:
            return None
        self._toks_list = toks  # for contiguous scans
        tokset = set(toks)

        hits = []
        for ticker, seqs in self.ticker_patterns.items():
            for seq in seqs:
                if len(seq) == 1:
                    if seq[0] in tokset:
                        hits.append(ticker)
                        break
                else:
                    if self._has_seq(tokset, seq):  # uses _toks_list inside
                        hits.append(ticker)
                        break

        return sorted(set(hits)) or None

    # ----------------------- Sector fallback -----------------------

    def _has_it_trigger(self, title: str, toks_set):
        """
        IT fallback is strict to avoid false positives from 'tech' in brand names.
        True if:
          - the original title has standalone 'IT' (uppercase), e.g. 'Nifty IT', OR
          - the title contains any of these phrases (case-insensitive):
            'information technology', 'nifty it', 'it sector', 'it stocks', 'it index',
            'software services', 'software'
        """
        # Standalone 'IT' (uppercase) in the original title
        if re.search(r"(?<![A-Za-z])IT(?![A-Za-z])", title):
            return True

        lower = title.lower()
        phrases = [
            "information technology",
            "nifty it",
            "it sector",
            "it stocks",
            "it index",
            "software services",
            "software",
        ]
        return any(p in lower for p in phrases)

    def _has_banks_trigger(self, title: str, toks_set):
        """
        Banks fallback with verb guard and context:
          - Do NOT trigger on 'banks on' (verb)
          - Trigger on 'Nifty Bank' / 'Bank Nifty' / 'banking'
          - If 'bank/banks' present, require contextual neighbors (sector/index/nifty/psu/private/lender/loan/credit/rbi/nbfc)
        """
        lower = title.lower()

        # Guard: verb phrase 'banks on'
        if re.search(r"\bbanks?\s+on\b", lower):
            return False

        # Strong signals
        if re.search(r"\bnifty\s+bank\b|\bbank\s+nifty\b|\bbanking\b", lower):
            return True

        # Contextual requirement
        if ("bank" in toks_set) or ("banks" in toks_set):
            ctx = {
                "sector", "stocks", "index", "nifty",
                "psu", "private",
                "lender", "lenders", "loan", "loans", "credit",
                "rbi", "banking", "nbfc"
            }
            if any(c in toks_set for c in ctx):
                return True

        return False

    def _sector_fallback_tags(self, title: str, toks_set):
        found = set()
        for key, variants in self.SECTOR_TRIGGERS.items():
            if key == "it":
                if self._has_it_trigger(title, toks_set):
                    found.add("information-technology")
                continue
            if key == "banks":
                if self._has_banks_trigger(title, toks_set):
                    found.add("banks")
                continue
            if any(v in toks_set for v in variants):
                # normalize plural roots (banks -> banks, autos -> autos)
                if key == "autos":
                    found.add("autos")
                else:
                    found.add(key)
        return sorted(found)

    # ----------------------- Sitemap parser -----------------------

    def parse_sitemap(self, response):
        if response.status != 200:
            self.logger.warning(f"Sitemap {response.url} -> HTTP {response.status}; body_len={len(response.text)}")
            return

        urls  = response.xpath("//*[local-name()='url']/*[local-name()='loc']/text()").getall()
        dates = response.xpath("//*[local-name()='url']/*[local-name()='lastmod']/text()").getall()
        titles = response.xpath("//*[local-name()='url']/*[local-name()='news']/*[local-name()='news']/*[local-name()='title']/text()").getall()
        if not titles:
            titles = response.xpath("//*[local-name()='title']/text()").getall()

        self.logger.info(f"🧭 Found {len(urls)} URLs from sitemap {response.url}")

        for idx, (url, lastmod) in enumerate(zip(urls, dates)):
            if not self.is_relevant(url):
                continue

            title = titles[idx] if idx < len(titles) and titles[idx] else self.slug_to_title(url)
            title = (title or "").strip()

            # 1) Resolve tickers from headline (phrase-first)
            tickers = self.resolve_ticker(title)

            # 2) If we have tickers -> emit them (no sector fan-out)
            if tickers:
                # derive sectors from tickers (optional, as before)
                sectors = set()
                for tkr in tickers:
                    sectors.update(TICKER_TO_SECTORS.get(tkr, []))
                sectors_final = sorted(sectors)

            else:
                # 3) Sector fallback only if allowed keywords appear; otherwise skip
                toks = self._norm_tokens(self._tok(title))
                toks_set = set(toks)
                sectors_final = self._sector_fallback_tags(title, toks_set)
                if not sectors_final:
                    continue  # skip if neither tickers nor whitelisted sector cues

            item = NewsScraperItem()
            item["source"] = "moneycontrol"
            item["url"] = url
            item["headline"] = title
            item["timestamp"] = lastmod
            item["ticker"] = tickers  # None when coming from sector-only fallback
            item["sectors"] = sectors_final
            yield item
