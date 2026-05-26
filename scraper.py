"""
scraper.py — Playwright scraper for the exact UNODC TRACK search page.

Targets the URL exactly as the user provided (sorted by year desc, title asc,
no extra filters). Intercepts XHR/Fetch to auto-discover the backend API;
falls back to DOM scraping if needed.
"""
import asyncio
import json
import logging
import re
from urllib.parse import urljoin, urlparse

from playwright.async_api import async_playwright

log = logging.getLogger(__name__)

# Exact URL as provided — no modifications
TRACK_URL = (
    "https://track.unodc.org/track/en/track/track-search-page.html"
    "?filters=%7B%22filters%22%3A%5B%5D%2C%22sortings%22%3A%5B%7B%22fieldName"
    "%22%3A%22literatureAbstract.bibliographicReference.year_s1%22%2C%22dir%22"
    "%3A%22desc%22%7D%2C%7B%22fieldName%22%3A%22literatureAbstract.title_s1"
    "%22%2C%22dir%22%3A%22asc%22%7D%5D%7D"
)

BASE_URL = "https://track.unodc.org"

API_HINTS = re.compile(
    r"(search|api|query|biblio|literature|solr|publication|filter|headless|results)",
    re.IGNORECASE,
)


async def _scrape(headless: bool = True, wait_ms: int = 6000) -> list[dict]:
    api_calls: list[dict] = []
    publications: list[dict] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1440, "height": 900},
        )
        page = await context.new_page()

        # ── Intercept XHR/Fetch ──────────────────────────────────────────
        async def on_request(req):
            if req.resource_type in ("xhr", "fetch") and API_HINTS.search(req.url):
                api_calls.append(
                    {
                        "url": req.url,
                        "method": req.method,
                        "post_data": req.post_data,
                        "headers": dict(req.headers),
                    }
                )

        async def on_response(resp):
            if resp.request.resource_type in ("xhr", "fetch") and API_HINTS.search(resp.url):
                try:
                    body = await resp.json()
                    # Attach response body to the matching api_call
                    for call in reversed(api_calls):
                        if call["url"] == resp.url:
                            call["response_body"] = body
                            break
                except Exception:
                    pass

        page.on("request", on_request)
        page.on("response", on_response)

        log.info(f"Loading: {TRACK_URL}")
        try:
            await page.goto(TRACK_URL, wait_until="networkidle", timeout=35000)
        except Exception as e:
            log.warning(f"Page load warning: {e}")

        await page.wait_for_timeout(wait_ms)

        # ── Try to get results from intercepted API responses ────────────
        for call in api_calls:
            body = call.get("response_body")
            if not body:
                continue
            pubs = _parse_api_response(body)
            if pubs:
                log.info(f"API response parsed: {len(pubs)} pubs from {call['url'][:80]}")
                publications.extend(pubs)
                break

        # ── Fall back to DOM scraping ────────────────────────────────────
        if not publications:
            log.info("No API results — falling back to DOM scraping")
            publications = await _dom_scrape(page)

        # ── Paginate ─────────────────────────────────────────────────────
        for _ in range(30):
            try:
                btn = page.locator(
                    "button:has-text('Load more'), "
                    "a:has-text('Load more'), "
                    "[data-testid='load-more'], "
                    ".load-more, .pagination__next, "
                    "button:has-text('Show more')"
                ).first
                if await btn.is_visible(timeout=2000):
                    log.info("Clicking load-more…")
                    await btn.click()
                    await page.wait_for_timeout(3000)

                    # Try API first
                    new_api_pubs = []
                    for call in reversed(api_calls):
                        body = call.get("response_body")
                        if body:
                            new_api_pubs = _parse_api_response(body)
                            if new_api_pubs:
                                break

                    more = new_api_pubs or await _dom_scrape(page)
                    existing = {p["id"] for p in publications}
                    for pub in more:
                        if pub["id"] not in existing:
                            publications.append(pub)
                            existing.add(pub["id"])
                else:
                    break
            except Exception:
                break

        await browser.close()

    log.info(f"Total publications collected: {len(publications)}")
    return publications


async def _dom_scrape(page) -> list[dict]:
    """Parse rendered DOM for publication cards."""
    pubs = []
    selectors = [
        "[class*='result-item']",
        "[class*='publication']",
        "[class*='search-result']",
        "article",
        "[class*='card']",
        "li[class*='item']",
    ]
    cards = []
    for sel in selectors:
        found = await page.query_selector_all(sel)
        if found:
            cards = found
            break

    for card in cards:
        try:
            title_el = await card.query_selector(
                "h2, h3, h4, [class*='title'], a[href*='resource'], a[href*='track']"
            )
            title = (await title_el.inner_text()).strip() if title_el else ""
            if not title or len(title) < 5:
                continue

            link_el = await card.query_selector("a[href]")
            href = await link_el.get_attribute("href") if link_el else ""
            pub_url = urljoin(BASE_URL, href) if href else ""

            year_text = ""
            for year_sel in ["[class*='year']", "[class*='date']", "time", "span"]:
                el = await card.query_selector(year_sel)
                if el:
                    year_text = (await el.inner_text()).strip()
                    if re.search(r"20\d{2}", year_text):
                        break

            year = _extract_year(year_text) or _extract_year(pub_url)
            pub_id = _url_to_id(pub_url) or re.sub(r"\W+", "_", title[:40])

            pubs.append(
                {
                    "id": pub_id,
                    "title": title,
                    "year": year,
                    "url": pub_url,
                    "pdf_url": None,
                    "abstract": "",
                    "authors": [],
                    "doc_type": "",
                    "countries": [],
                    "source": "dom",
                }
            )
        except Exception as e:
            log.debug(f"Card parse error: {e}")

    return pubs


def _parse_api_response(data) -> list[dict]:
    """Normalise various API response shapes to our publication format."""
    items = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("items", "results", "documents", "hits", "docs", "data"):
            candidate = data.get(key)
            if isinstance(candidate, list):
                items = candidate
                break
            if isinstance(candidate, dict) and "hits" in candidate:
                items = candidate["hits"]
                break
        if not items and "response" in data:
            items = data["response"].get("docs", [])

    pubs = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if "_source" in item:
            item = item["_source"]

        title = (
            item.get("title")
            or item.get("literatureAbstract.title_s1")
            or item.get("name", "")
        )
        if not title:
            continue

        year_raw = (
            item.get("year")
            or item.get("literatureAbstract.bibliographicReference.year_s1")
            or item.get("publicationDate", "")
        )
        year = _extract_year(str(year_raw))

        url = item.get("url") or item.get("friendlyURL") or item.get("link") or ""
        if url and not url.startswith("http"):
            url = urljoin(BASE_URL, url)

        pdf_url = item.get("pdf_url") or item.get("fileUrl") or item.get("pdfUrl")

        abstract = (
            item.get("abstract")
            or item.get("description")
            or item.get("literatureAbstract.abstract_s1", "")
        )

        authors_raw = item.get("authors") or item.get("author") or []
        if isinstance(authors_raw, str):
            authors = [a.strip() for a in re.split(r"[;,]", authors_raw) if a.strip()]
        else:
            authors = [str(a) for a in (authors_raw if isinstance(authors_raw, list) else [])]

        doc_type = (
            item.get("type")
            or item.get("documentType")
            or item.get("literatureAbstract.documentType_s1", "")
        )

        pub_id = str(
            item.get("id") or item.get("uuid") or item.get("_id") or ""
        ) or _url_to_id(url) or re.sub(r"\W+", "_", title[:40])

        pubs.append(
            {
                "id": pub_id,
                "title": title,
                "year": year,
                "url": url,
                "pdf_url": pdf_url,
                "abstract": abstract,
                "authors": authors,
                "doc_type": doc_type,
                "countries": [],
                "source": "api",
                "raw": {k: v for k, v in item.items() if k != "raw"},
            }
        )
    return pubs


def _extract_year(text: str) -> int | None:
    m = re.search(r"\b(20\d{2})\b", str(text))
    return int(m.group(1)) if m else None


def _url_to_id(url: str) -> str:
    if not url:
        return ""
    path = urlparse(url).path.rstrip("/")
    return path.split("/")[-1]


def scrape(headless: bool = True) -> list[dict]:
    """Synchronous entry point."""
    return asyncio.run(_scrape(headless=headless))
