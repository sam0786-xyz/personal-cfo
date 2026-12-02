"""Credit card alerts: purchases on the card, kept apart from the bank wallet.

A card purchase is not money leaving the bank account (that happens when the
bill is paid, and the bank pipeline sees that payment), so card alerts never
touch the wallet balance. They are stored in ``cfo_state/card``: the latest
available limit, and the recent purchases.

Alerts are read with a fixed pattern, not a model: the card's alert emails have
a stable wording, and nothing from them is sent anywhere. An email that does not
match is skipped (and logged without its contents).
"""

import hashlib
import logging
import re
from datetime import datetime

from app import config, security, state
from app.config import IST

logger = logging.getLogger("personal-cfo")

MAX_CARD_PURCHASES = 100  # the document keeps only the newest purchases

# "INR 120.00 was spent using your EXAMPLE BANK Credit Card ending XX0000 at ACME STORE on 01 JAN 2026 at 10:00 AM."
PURCHASE = re.compile(
    r"INR\s*(?P<amount>[\d,]+(?:\.\d+)?)\s+was spent using your .*?Credit Card ending\s+\S+\s+at\s+(?P<merchant>.+?)\s+"
    r"on\s+(?P<date>\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s+at\s+(?P<time>\d{1,2}:\d{2}\s*[AP]M)",
    re.IGNORECASE | re.DOTALL,
)
AVAILABLE = re.compile(r"Available\s+Limit\s*:?\s*INR\s*(?P<limit>[\d,]+(?:\.\d+)?)", re.IGNORECASE)


def is_card_alert_subject(subject: str) -> bool:
    """Only card debit alerts pass; statements, offers, and anything credential-related do not."""
    subject_lower = (subject or "").lower()
    if any(kw in subject_lower for kw in security.BLOCK_KEYWORDS):
        return False
    return "credit card" in subject_lower and "debit alert" in subject_lower


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def parse_card_alert(body: str) -> dict | None:
    """Amount, merchant, time, and available limit from a card purchase alert, or None if it does not match."""
    text = " ".join((body or "").split())
    purchase, available = PURCHASE.search(text), AVAILABLE.search(text)
    if not purchase or not available:
        return None
    try:
        occurred_at = datetime.strptime(f"{purchase['date']} {purchase['time'].replace(' ', '')}", "%d %b %Y %I:%M%p").replace(tzinfo=IST)
    except ValueError:
        return None
    return {
        "amount": round(_number(purchase["amount"]), 2),
        "merchant": purchase["merchant"].strip(),
        "occurred_at": occurred_at.isoformat(),
        "available_limit": int(_number(available["limit"])),
    }


def card_doc():
    return state.get_db().collection("cfo_state").document("card")


def apply_card_alert(card: dict, alert: dict, now: datetime) -> bool:
    """Record the purchase (once) and the available limit, if this alert is the newest. Returns True if new."""
    key = f"{alert['occurred_at']}|{alert['amount']}|{alert['merchant']}|{alert['available_limit']}"
    purchase_id = hashlib.sha256(key.encode()).hexdigest()[:16]
    purchases = card.get("purchases") or []
    if any(p.get("id") == purchase_id for p in purchases):
        return False
    purchases.insert(0, {"id": purchase_id, "occurred_at": alert["occurred_at"], "amount": alert["amount"], "merchant": alert["merchant"]})
    purchases.sort(key=lambda p: p["occurred_at"], reverse=True)
    card["purchases"] = purchases[:MAX_CARD_PURCHASES]
    if not card.get("available_limit_at") or alert["occurred_at"] >= card["available_limit_at"]:
        card["available_limit"] = alert["available_limit"]
        card["available_limit_at"] = alert["occurred_at"]
    card.setdefault("tracking_since", alert["occurred_at"])
    card["tracking_since"] = min(card["tracking_since"], alert["occurred_at"])
    card["updated_at"] = now.isoformat()
    return True


def record_card_alert(alert: dict) -> bool:
    def callback(txn):
        doc = card_doc()
        snapshot = doc.get(transaction=txn)
        card = snapshot.to_dict() if snapshot.exists else {}
        created = apply_card_alert(card, alert, datetime.now(IST))
        if created:
            txn.set(doc, card)
        return created

    return state.run_transaction(callback)


def load_card() -> dict | None:
    snapshot = card_doc().get()
    return snapshot.to_dict() if snapshot.exists else None


def is_card_sender(sender: str) -> bool:
    return bool(config.CARD_ALERT_SENDER) and config.CARD_ALERT_SENDER in (sender or "").lower()
