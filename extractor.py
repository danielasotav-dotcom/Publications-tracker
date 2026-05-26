"""
extractor.py — Download PDF + Claude AI extraction per publication.
"""
import io
import json
import logging
import re

import requests

log = logging.getLogger(__name__)

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_TEXT_CHARS = 40_000

_SESSION = None


def _session() -> requests.Session:
    global _SESSION
    if _SESSION is None:
        _SESSION = requests.Session()
        _SESSION.headers["User-Agent"] = (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
    return _SESSION


def _find_pdf_url(pub_url: str) -> str | None:
    if not pub_url:
        return None
    try:
        resp = _session().get(pub_url, timeout=15)
        resp.raise_for_status()
        from urllib.parse import urljoin
        hrefs = re.findall(r'href=["\']([^"\']*\.pdf[^"\']*)["\']', resp.text, re.I)
        if hrefs:
            return urljoin(pub_url, hrefs[0])
    except Exception as e:
        log.debug(f"PDF link search failed: {e}")
    return None


def _download_pdf(pdf_url: str) -> bytes | None:
    try:
        resp = _session().get(pdf_url, timeout=30, stream=True)
        resp.raise_for_status()
        chunks, total = [], 0
        for chunk in resp.iter_content(65536):
            chunks.append(chunk)
            total += len(chunk)
            if total > MAX_PDF_BYTES:
                break
        return b"".join(chunks)
    except Exception as e:
        log.warning(f"PDF download failed: {e}")
        return None


def _pdf_to_text(pdf_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(pdf_bytes))
        return "\n".join((p.extract_text() or "") for p in reader.pages[:30])[:MAX_TEXT_CHARS]
    except Exception as e:
        log.warning(f"PDF text extraction failed: {e}")
        return ""


def _claude_extract(text: str, pub: dict, api_key: str) -> dict:
    import anthropic

    client = anthropic.Anthropic(api_key=api_key)
    prompt = f"""Publication metadata:
Title: {pub.get('title', '')}
Year: {pub.get('year', '')}
URL: {pub.get('url', '')}

Document text:
---
{text[:MAX_TEXT_CHARS]}
---

Return ONLY valid JSON (no markdown) with:
{{
  "title": "confirmed title",
  "year": <integer or null>,
  "authors": ["..."],
  "doc_type": "Report / Policy Brief / Statistical Bulletin / etc.",
  "summary": "2-3 sentence executive summary",
  "statistics": [
    {{"label": "short label", "value": "numeric value with unit", "context": "one sentence"}}
  ],
  "countries": ["country names explicitly analysed"],
  "topics": ["main topics / drug types / crime categories"],
  "key_finding": "single most important finding in one sentence"
}}
Limit statistics to the 6 most significant numeric facts.
Only include countries the document specifically analyses, not just mentions."""

    try:
        msg = client.messages.create(
            model="claude-haiku-4-5-20251001",
            max_tokens=1500,
            messages=[{"role": "user", "content": prompt}],
            system="You are a document analyst for UNODC publications. Reply with valid JSON only.",
        )
        raw = msg.content[0].text.strip()
        raw = re.sub(r"^```(?:json)?\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
        return json.loads(raw)
    except json.JSONDecodeError as e:
        log.warning(f"JSON parse error: {e}")
        return {}
    except Exception as e:
        log.error(f"Claude API error: {e}")
        return {}


def enrich(pub: dict, api_key: str) -> dict:
    """Enrich a single publication: find PDF → extract text → Claude."""
    pub = dict(pub)
    pub.setdefault("extracted", {})

    pdf_url = pub.get("pdf_url")
    if not pdf_url and pub.get("url"):
        pdf_url = _find_pdf_url(pub["url"])
        pub["pdf_url"] = pdf_url

    text = ""
    if pdf_url:
        pdf_bytes = _download_pdf(pdf_url)
        if pdf_bytes:
            text = _pdf_to_text(pdf_bytes)
            try:
                import store as _store
                _store.save_pdf(pub["id"], pdf_bytes)
            except Exception:
                pass

    source_text = text or pub.get("abstract", "")
    if source_text:
        extracted = _claude_extract(source_text, pub, api_key)
        pub["extracted"] = extracted
        for field in ("title", "year", "authors", "doc_type", "countries", "topics"):
            if extracted.get(field) and not pub.get(field):
                pub[field] = extracted[field]
    else:
        pub["extracted"] = {"note": "No document text available"}

    pub["enriched"] = True
    return pub
