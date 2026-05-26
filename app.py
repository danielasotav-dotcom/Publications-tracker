#!/usr/bin/env python3
"""
app.py — UNODC TRACK Publication Monitor
=========================================
Local Flask web app. Run with:  python app.py
Then open:  http://localhost:5000

Routes:
  GET  /                     — Publication list
  GET  /publication/<id>     — Per-publication infographic
  POST /refresh              — Trigger a fresh scrape
  POST /enrich/<id>          — Run Claude extraction for one publication
  GET  /api/publications     — JSON dump of all stored publications
  GET  /status               — JSON status
"""
import json
import logging
import os
import sys
import threading
from datetime import datetime
from pathlib import Path

from flask import Flask, render_template, jsonify, redirect, url_for, request, abort

# ── Bootstrap ──────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(BASE_DIR / "monitor.log", encoding="utf-8"),
    ],
)
log = logging.getLogger(__name__)

app = Flask(__name__, template_folder=str(BASE_DIR / "templates"))

CONFIG_FILE = BASE_DIR / "config.json"
_scrape_lock = threading.Lock()
_scrape_status = {"running": False, "last_run": None, "last_count": 0, "error": None}


def load_config() -> dict:
    # Environment variables take priority (used in production / Railway).
    # Falls back to config.json for local development.
    env_key  = os.environ.get("ANTHROPIC_API_KEY", "")
    env_smtp = os.environ.get("GMAIL_APP_PASSWORD", "")
    env_user = os.environ.get("GMAIL_USER", "danielasota.v@gmail.com")

    if env_key or env_smtp:
        return {
            "anthropic_api_key": env_key,
            "email": {
                "sender":        env_user,
                "recipient":     os.environ.get("ALERT_EMAIL", env_user),
                "smtp_host":     "smtp.gmail.com",
                "smtp_port":     587,
                "smtp_user":     env_user,
                "smtp_password": env_smtp,
            },
        }

    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return json.load(f)

    return {"anthropic_api_key": ""}


# ── Demo data (used when store is empty) ──────────────────────────────────
DEMO_PUBLICATIONS = [
    {
        "id": "demo-cocaine-2026",
        "title": "Global Report on Cocaine 2026",
        "year": 2026,
        "url": "https://track.unodc.org/track/en/track/resourcehub/2026/cocaine-report.html",
        "pdf_url": None,
        "doc_type": "Statistical Bulletin",
        "authors": ["UNODC Research and Trend Analysis Branch"],
        "abstract": "This report examines global cocaine markets, including production, trafficking, and use.",
        "countries": ["Colombia", "Peru", "Bolivia", "United States", "Brazil", "Netherlands"],
        "topics": ["cocaine", "drug trafficking", "seizures", "cultivation"],
        "enriched": True,
        "is_new": True,
        "extracted": {
            "title": "Global Report on Cocaine 2026",
            "year": 2026,
            "doc_type": "Statistical Bulletin",
            "summary": (
                "The 2026 Global Cocaine Report documents record seizures of 2,800 tonnes worldwide, "
                "a 14% increase over the prior year. Andean coca cultivation reached an all-time high "
                "while trafficking routes increasingly diversified toward West Africa and Southeast Asia."
            ),
            "key_finding": "Global cocaine seizures reached a record 2,800 tonnes — up 14% year-on-year.",
            "statistics": [
                {"label": "Cocaine seized globally",      "value": "2,800 t",  "context": "Record high in 2025, up 14% from prior year"},
                {"label": "Andean coca area increase",    "value": "38%",      "context": "Net cultivation area expanded over five years"},
                {"label": "Arrests (cocaine-related)",    "value": "420,000",  "context": "Global arrests attributable to cocaine trafficking"},
                {"label": "Street-level price decline",   "value": "−12%",     "context": "Average retail price drop in Europe (inflation-adjusted)"},
                {"label": "Purity at retail level",       "value": "67%",      "context": "Average cocaine purity in European markets"},
                {"label": "New trafficking routes",       "value": "3",        "context": "Major new corridors identified via West Africa, Asia"},
            ],
            "countries": ["Colombia", "Peru", "Bolivia", "United States", "Brazil", "Netherlands"],
            "topics": ["cocaine", "drug trafficking", "seizures", "cultivation", "money laundering"],
        },
    },
    {
        "id": "demo-corruption-2026",
        "title": "Corruption in the Extractive Sector: A Regional Assessment 2026",
        "year": 2026,
        "url": "https://track.unodc.org/track/en/track/resourcehub/2026/extractive-corruption.html",
        "pdf_url": None,
        "doc_type": "Research Report",
        "authors": ["UNODC", "OECD Anti-Corruption Division"],
        "abstract": "Evaluates anti-corruption frameworks in extractive industries across four regions.",
        "countries": ["Nigeria", "Democratic Republic of Congo", "Indonesia", "Kazakhstan"],
        "topics": ["corruption", "extractive industries", "beneficial ownership", "money laundering"],
        "enriched": True,
        "is_new": False,
        "extracted": {
            "title": "Corruption in the Extractive Sector: A Regional Assessment 2026",
            "year": 2026,
            "doc_type": "Research Report",
            "summary": (
                "Only 22% of sampled extractive firms comply with beneficial ownership disclosure, "
                "enabling significant money-laundering risks. Illicit financial flows tied to resource "
                "extraction are estimated at $1.1 trillion annually across the four regions studied."
            ),
            "key_finding": "22% compliance rate with beneficial ownership disclosure in sampled extractive firms.",
            "statistics": [
                {"label": "Ownership disclosure compliance", "value": "22%",    "context": "Share of sampled firms meeting disclosure requirements"},
                {"label": "Annual illicit financial flows",  "value": "$1.1 T", "context": "Estimated flows tied to extractive resource sectors"},
                {"label": "Countries assessed",              "value": "4",      "context": "Nigeria, DRC, Indonesia, Kazakhstan"},
                {"label": "Firms in sample",                 "value": "340",    "context": "Extractive companies across the four regions"},
            ],
            "countries": ["Nigeria", "Democratic Republic of Congo", "Indonesia", "Kazakhstan"],
            "topics": ["corruption", "extractive industries", "beneficial ownership", "UNCAC"],
        },
    },
    {
        "id": "demo-drugs-asiapacific-2026",
        "title": "Drug Use and Health Consequences: Asia-Pacific Overview 2026",
        "year": 2026,
        "url": "https://track.unodc.org/track/en/track/resourcehub/2026/drugs-asia-pacific.html",
        "pdf_url": None,
        "doc_type": "Policy Brief",
        "authors": ["UNODC Regional Office for Southeast Asia and the Pacific"],
        "abstract": "Reviews drug use trends and health consequences across the Asia-Pacific region.",
        "countries": ["Thailand", "Myanmar", "Philippines", "Japan", "Australia", "China"],
        "topics": ["methamphetamine", "harm reduction", "drug use", "health"],
        "enriched": True,
        "is_new": False,
        "extracted": {
            "title": "Drug Use and Health Consequences: Asia-Pacific Overview 2026",
            "year": 2026,
            "doc_type": "Policy Brief",
            "summary": (
                "Methamphetamine remains the dominant drug of concern across Asia-Pacific, with seizures "
                "reaching 190 tonnes in 2025. Harm reduction coverage is critically low — fewer than 5% "
                "of people who inject drugs access needle-syringe programmes in the region."
            ),
            "key_finding": "Methamphetamine seizures hit 190 tonnes in 2025, a regional record.",
            "statistics": [
                {"label": "Meth seized (Asia-Pacific)",     "value": "190 t",  "context": "2025 total — highest on record"},
                {"label": "Harm reduction coverage",        "value": "<5%",    "context": "PWID accessing needle-syringe programmes"},
                {"label": "Drug-related deaths reported",   "value": "42,000", "context": "Across the Asia-Pacific region in 2025"},
                {"label": "Opioid use disorder treatment",  "value": "8%",     "context": "Share of people with OUD receiving treatment"},
            ],
            "countries": ["Thailand", "Myanmar", "Philippines", "Japan", "Australia"],
            "topics": ["methamphetamine", "harm reduction", "opioids", "PWID", "drug policy"],
        },
    },
]


def get_publications() -> list[dict]:
    import store
    pubs = store.get_all()
    if not pubs:
        return DEMO_PUBLICATIONS
    return pubs


# ── Routes ─────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    pubs = get_publications()
    cfg = load_config()
    last_checked = None
    try:
        import store
        last_checked = store.get_last_checked()
    except Exception:
        pass
    return render_template(
        "index.html",
        publications=pubs,
        total=len(pubs),
        new_count=sum(1 for p in pubs if p.get("is_new")),
        last_checked=last_checked,
        scrape_status=_scrape_status,
        is_demo=(pubs == DEMO_PUBLICATIONS),
    )


@app.route("/publication/<pub_id>")
def publication(pub_id: str):
    import store
    pub = store.get_one(pub_id)

    # Fall back to demo data
    if not pub:
        pub = next((p for p in DEMO_PUBLICATIONS if p["id"] == pub_id), None)
    if not pub:
        abort(404)

    return render_template("publication.html", pub=pub)


@app.route("/refresh", methods=["POST"])
def refresh():
    """Trigger a non-blocking scrape in a background thread."""
    if _scrape_status["running"]:
        return jsonify({"status": "already_running"}), 202

    def _run():
        with _scrape_lock:
            _scrape_status["running"] = True
            _scrape_status["error"] = None
            try:
                import store
                from scraper import scrape

                log.info("Starting scrape…")
                scraped = scrape()
                seen = store.get_seen_ids()
                new_ids = [p["id"] for p in scraped if p["id"] not in seen]

                # Mark new flag
                for pub in scraped:
                    pub["is_new"] = pub["id"] in new_ids

                store.upsert_many(scraped)
                _scrape_status["last_count"] = len(new_ids)
                log.info(f"Scrape done: {len(scraped)} total, {len(new_ids)} new")

                # Auto-enrich new publications if API key configured
                cfg = load_config()
                if cfg.get("anthropic_api_key") and new_ids:
                    from extractor import enrich
                    for pid in new_ids:
                        pub = store.get_one(pid)
                        if pub and not pub.get("enriched"):
                            enriched = enrich(pub, cfg["anthropic_api_key"])
                            store.upsert(enriched)

                # Send email alert if configured
                cfg = load_config()
                if cfg.get("email", {}).get("smtp_password") and new_ids:
                    from alerter import send_alert
                    new_pubs = [store.get_one(pid) for pid in new_ids if store.get_one(pid)]
                    send_alert(new_pubs, cfg)

            except Exception as e:
                log.error(f"Scrape failed: {e}", exc_info=True)
                _scrape_status["error"] = str(e)
            finally:
                _scrape_status["running"] = False
                _scrape_status["last_run"] = datetime.utcnow().isoformat()

    threading.Thread(target=_run, daemon=True).start()
    return jsonify({"status": "started"}), 202


@app.route("/enrich/<pub_id>", methods=["POST"])
def enrich_one(pub_id: str):
    """Run Claude enrichment for a single publication."""
    import store
    cfg = load_config()
    if not cfg.get("anthropic_api_key"):
        return jsonify({"error": "No Anthropic API key configured"}), 400

    pub = store.get_one(pub_id)
    if not pub:
        return jsonify({"error": "Publication not found"}), 404

    try:
        from extractor import enrich
        enriched = enrich(pub, cfg["anthropic_api_key"])
        store.upsert(enriched)
        return jsonify({"status": "ok", "pub_id": pub_id})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/publications")
def api_publications():
    return jsonify(get_publications())


@app.route("/status")
def status():
    import store
    return jsonify(
        {
            "total_publications": store.count(),
            "last_checked": store.get_last_checked(),
            "scrape_running": _scrape_status["running"],
            "last_scrape_new": _scrape_status["last_count"],
            "error": _scrape_status["error"],
        }
    )


# ── Entry point ────────────────────────────────────────────────────────────
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    is_local = os.environ.get("RAILWAY_ENVIRONMENT") is None

    print("\n" + "=" * 56)
    print("  UNODC TRACK Publication Monitor")
    print(f"  http://{'localhost' if is_local else '0.0.0.0'}:{port}")
    print("=" * 56 + "\n")

    # Seed demo data on first run (local only — Railway uses persistent volume)
    if is_local:
        try:
            import store
            if store.count() == 0:
                store.upsert_many(DEMO_PUBLICATIONS)
                log.info("Demo data loaded — click Refresh to fetch live publications")
        except Exception:
            pass
        import webbrowser
        threading.Timer(1.2, lambda: webbrowser.open(f"http://localhost:{port}")).start()

    # Bind to 0.0.0.0 so Railway (and other cloud hosts) can route traffic in
    app.run(host="0.0.0.0", port=port, debug=False)
