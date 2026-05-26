"""
alerter.py — Email alert for new UNODC TRACK publications.
Uses Gmail SMTP with an App Password.
"""
import logging
import smtplib
from datetime import datetime
from email import encoders
from email.mime.base import MIMEBase
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

log = logging.getLogger(__name__)


def send_alert(new_publications: list[dict], cfg: dict) -> bool:
    if not new_publications:
        return False

    email_cfg = cfg.get("email", {})
    if not email_cfg.get("smtp_password"):
        log.warning("No SMTP password configured — skipping email alert")
        return False

    sender    = email_cfg.get("sender",    "danielasota.v@gmail.com")
    recipient = email_cfg.get("recipient", "danielasota.v@gmail.com")
    count     = len(new_publications)

    rows = ""
    for pub in new_publications[:20]:
        title    = pub.get("title", "Untitled")
        url      = pub.get("url", "")
        year     = pub.get("year", "")
        doc_type = pub.get("doc_type") or (pub.get("extracted") or {}).get("doc_type", "")
        countries = pub.get("countries") or []
        summary  = (pub.get("extracted") or {}).get("summary", "")
        title_cell = f'<a href="{url}" style="color:#00d4aa">{title}</a>' if url else title
        rows += f"""
        <tr style="border-bottom:1px solid #222c3f">
          <td style="padding:10px 8px;font-size:13px;color:#e8edf5;vertical-align:top">
            {title_cell}
            {f'<div style="font-size:11px;color:#7a8599;margin-top:3px">{summary}</div>' if summary else ''}
          </td>
          <td style="padding:10px 8px;font-size:12px;color:#4f9cf9;white-space:nowrap;vertical-align:top">{year}</td>
          <td style="padding:10px 8px;font-size:11px;color:#f9a84f;vertical-align:top">{doc_type}</td>
          <td style="padding:10px 8px;font-size:11px;color:#7a8599;vertical-align:top">{", ".join(countries[:3])}</td>
        </tr>"""

    html = f"""<!DOCTYPE html><html><body style="font-family:system-ui,sans-serif;background:#0b0f1a;color:#e8edf5;padding:24px">
<table width="100%" cellpadding="0" cellspacing="0" style="max-width:700px;margin:0 auto">
  <tr><td style="padding-bottom:20px;border-bottom:1px solid #222c3f">
    <div style="font-size:10px;letter-spacing:2px;text-transform:uppercase;color:#00d4aa;margin-bottom:6px">UNODC TRACK Monitor</div>
    <h1 style="font-size:22px;font-weight:900;color:#fff;margin:0 0 4px">{count} New Publication{'s' if count!=1 else ''}</h1>
    <p style="color:#7a8599;font-size:13px;margin:0">{datetime.utcnow().strftime('%B %d, %Y')}</p>
  </td></tr>
  <tr><td style="padding-top:20px">
    <table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;border:1px solid #222c3f;border-radius:8px;overflow:hidden">
      <thead><tr style="background:#141927">
        <th style="padding:9px 8px;text-align:left;font-size:10px;text-transform:uppercase;letter-spacing:1px;color:#7a8599">Title</th>
        <th style="padding:9px 8px;text-align:left;font-size:10px;text-transform:uppercase;letter-spacing:1px;color:#7a8599">Year</th>
        <th style="padding:9px 8px;text-align:left;font-size:10px;text-transform:uppercase;letter-spacing:1px;color:#7a8599">Type</th>
        <th style="padding:9px 8px;text-align:left;font-size:10px;text-transform:uppercase;letter-spacing:1px;color:#7a8599">Countries</th>
      </tr></thead>
      <tbody>{rows}</tbody>
    </table>
    <p style="color:#7a8599;font-size:11px;margin-top:12px">
      View individual infographics at http://localhost:5000
    </p>
  </td></tr>
</table>
</body></html>"""

    msg = MIMEMultipart("mixed")
    msg["From"]    = sender
    msg["To"]      = recipient
    msg["Subject"] = (
        f"[UNODC TRACK] {count} new publication{'s' if count!=1 else ''} — "
        f"{datetime.utcnow().strftime('%b %d, %Y')}"
    )
    msg.attach(MIMEText(html, "html"))

    try:
        with smtplib.SMTP(
            email_cfg.get("smtp_host", "smtp.gmail.com"),
            email_cfg.get("smtp_port", 587),
        ) as server:
            server.ehlo()
            server.starttls()
            server.login(email_cfg.get("smtp_user", sender), email_cfg["smtp_password"])
            server.sendmail(sender, recipient, msg.as_string())
        log.info(f"Alert sent to {recipient}")
        return True
    except smtplib.SMTPAuthenticationError:
        log.error(
            "Gmail auth failed. Generate an App Password:\n"
            "  Google Account → Security → 2-Step Verification → App Passwords"
        )
        return False
    except Exception as e:
        log.error(f"Email failed: {e}")
        return False
