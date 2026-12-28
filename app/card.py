"""Credit card alerts: purchases on the cards, kept apart from the bank wallet.

A card purchase is not money leaving the bank account (that happens when the
bill is paid, and the bank pipeline sees that payment), so card alerts never
touch the wallet balance. Each card has its own document in ``cfo_state``
(``card`` for the IDFC FIRST card, ``card_icici`` for the ICICI card): the
latest available limit, the recent purchases, and the recent bill payments
when the bank emails them.

Alerts are read with a fixed pattern, not a model: the card's alert emails have
a stable wording, and nothing from them is sent anywhere. An email that does not
match is skipped (and logged without its contents).
"""

import copy
import hashlib
import logging
import re
from datetime import datetime, timedelta

from app import config, security, state
from app.config import IST

logger = logging.getLogger("personal-cfo")

MAX_CARD_PURCHASES = 100  # the document keeps only the newest purchases
MAX_CARD_PAYMENTS = 24
IDFC, ICICI = "idfc", "icici"

# "INR 120.00 was spent using your EXAMPLE BANK Credit Card ending XX0000 at ACME STORE on 01 JAN 2026 at 10:00 AM."
PURCHASE = re.compile(
    r"INR\s*(?P<amount>[\d,]+(?:\.\d+)?)\s+was spent using your .*?Credit Card ending\s+\S+\s+at\s+(?P<merchant>.+?)\s+"
    r"on\s+(?P<date>\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s+at\s+(?P<time>\d{1,2}:\d{2}\s*[AP]M)",
    re.IGNORECASE | re.DOTALL,
)
AVAILABLE = re.compile(r"Available\s+Limit\s*:?\s*INR\s*(?P<limit>[\d,]+(?:\.\d+)?)", re.IGNORECASE)

# "Your ICICI Bank Credit Card XX0000 has been used for a transaction of INR 120.50 on Jan 05, 2026 at 10:15:00.
# Info: ACME STORE. The Available Credit Limit on your card is INR 7,340.00 and Total Credit Limit is INR 10,000.00."
ICICI_PURCHASE = re.compile(
    r"Credit Card\s+\S+\s+has been used for a transaction of INR\s*(?P<amount>[\d,]+(?:\.\d+)?)\s+"
    r"on\s+(?P<date>[A-Za-z]{3}\s+\d{1,2},\s*\d{4})\s+at\s+(?P<time>\d{1,2}:\d{2}(?::\d{2})?)\.?\s*Info:\s*(?P<merchant>.+?)\.?\s+"
    r"The Available Credit Limit on your card is INR\s*(?P<limit>[\d,]+(?:\.\d+)?)\s+"
    r"and Total Credit Limit is INR\s*(?P<total>[\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)
# "Payment of Rs. 900.00 was received on your EXAMPLE Credit Card ending with XX0000 on 05 Jan 2026."
IDFC_PAYMENT = re.compile(
    r"Payment of Rs\.?\s*(?P<amount>[\d,]+(?:\.\d+)?)\s+was received on your .{0,60}?Credit Card ending with\s+\S+\s+"
    r"on\s+(?P<date>\d{1,2}\s+[A-Za-z]{3}\s+\d{4})",
    re.IGNORECASE,
)
# "We have received payment of INR 900.00 on your ICICI Bank Credit Card account 0000 XXXX XXXX 0000 on 05-Jan-2026."
ICICI_PAYMENT = re.compile(
    r"received payment of INR\s*(?P<amount>[\d,]+(?:\.\d+)?)\s+on your ICICI Bank Credit Card account\s+.{0,40}?"
    r"\s+on\s+(?P<date>\d{1,2}-\s*[A-Za-z]{3}-\s*\d{4})",
    re.IGNORECASE,
)


def is_card_alert_subject(subject: str, key: str = IDFC) -> bool:
    """Only card alerts pass; anything credential-related does not. For the IDFC card only debit alerts
    and payment receipts pass; for the ICICI card any credit card email passes the subject check and must then match a pattern."""
    subject_lower = (subject or "").lower()
    if any(kw in subject_lower for kw in security.BLOCK_KEYWORDS) or "credit card" not in subject_lower:
        return False
    return key != IDFC or "debit alert" in subject_lower or subject_lower.startswith("payment received")


def _number(text: str) -> float:
    return float(text.replace(",", ""))


def parse_card_alert(body: str) -> dict | None:
    """A purchase (amount, merchant, time, available limit) or a bill payment from an IDFC card email, or None if it matches neither."""
    text = " ".join((body or "").split())
    if payment := IDFC_PAYMENT.search(text):
        try:
            paid_on = datetime.strptime(payment["date"], "%d %b %Y").date()
        except ValueError:
            return None
        return {"kind": "payment", "amount": round(_number(payment["amount"]), 2), "paid_on": paid_on.isoformat()}
    purchase, available = PURCHASE.search(text), AVAILABLE.search(text)
    if not purchase or not available:
        return None
    try:
        occurred_at = datetime.strptime(f"{purchase['date']} {purchase['time'].replace(' ', '')}", "%d %b %Y %I:%M%p").replace(tzinfo=IST)
    except ValueError:
        return None
    return {
        "kind": "purchase",
        "amount": round(_number(purchase["amount"]), 2),
        "merchant": purchase["merchant"].strip(),
        "occurred_at": occurred_at.isoformat(),
        "available_limit": int(_number(available["limit"])),
    }


def _icici_time(day: datetime, clock: str, received: datetime | None) -> datetime:
    """ICICI writes the time on a 12-hour clock without AM or PM (a purchase emailed at 8:27 PM says 08:26:25).
    The later reading is taken unless it is after the email arrived."""
    hour, minute, *second = (int(part) for part in clock.split(":"))
    first = day.replace(hour=hour, minute=minute, second=second[0] if second else 0)
    later = first + timedelta(hours=12)
    if hour >= 12 or received is None or later > received + timedelta(minutes=5):
        return first
    return later


def parse_icici_email(body: str, received: datetime | None) -> dict | None:
    """A purchase or a bill payment from an ICICI card email, or None if it matches neither."""
    text = " ".join((body or "").split())
    if purchase := ICICI_PURCHASE.search(text):
        try:
            day = datetime.strptime(" ".join(purchase["date"].replace(",", " ").split()), "%b %d %Y").replace(tzinfo=IST)
        except ValueError:
            return None
        return {
            "kind": "purchase",
            "amount": round(_number(purchase["amount"]), 2),
            "merchant": purchase["merchant"].strip(),
            "occurred_at": _icici_time(day, purchase["time"], received).isoformat(),
            "available_limit": int(_number(purchase["limit"])),
            "total_limit": int(_number(purchase["total"])),
        }
    if payment := ICICI_PAYMENT.search(text):
        try:
            paid_on = datetime.strptime(payment["date"].replace(" ", ""), "%d-%b-%Y").date()
        except ValueError:
            return None
        return {"kind": "payment", "amount": round(_number(payment["amount"]), 2), "paid_on": paid_on.isoformat()}
    return None


def parse_card_email(key: str, body: str, received: datetime | None = None) -> dict | None:
    return parse_icici_email(body, received) if key == ICICI else parse_card_alert(body)


def card_doc(key: str = IDFC):
    return state.get_db().collection("cfo_state").document("card" if key == IDFC else f"card_{key}")


def legacy_payment_id(paid_on: str, amount: float) -> str:
    """How payments were identified before their email was: two equal payments on one day looked the same."""
    return hashlib.sha256(f"payment|{paid_on}|{amount}".encode()).hexdigest()[:16]


def _apply_payment(card: dict, payment: dict, now: datetime) -> bool:
    # The banks' emails carry no payment reference, so the email itself identifies the payment.
    payment_id = hashlib.sha256(f"payment|{payment['message_id']}".encode()).hexdigest()[:16]
    payments = card.get("payments") or []
    if any(payment_id in (p["id"], p.get("alias")) for p in payments):
        return False
    old_id = legacy_payment_id(payment["paid_on"], payment["amount"])
    for p in payments:
        if p["id"] == old_id and "alias" not in p:
            p["alias"] = payment_id  # the same payment: SELFMAX knows it by the old ID, so that stays
            return False
    payments.insert(0, {"id": payment_id, "paid_on": payment["paid_on"], "amount": payment["amount"]})
    payments.sort(key=lambda p: p["paid_on"], reverse=True)
    card["payments"] = payments[:MAX_CARD_PAYMENTS]
    card["updated_at"] = now.isoformat()
    return True


def apply_card_alert(card: dict, alert: dict, now: datetime) -> bool:
    """Record the purchase or payment (once), and the limits if this purchase alert is the newest. Returns True if new."""
    if alert["kind"] == "payment":
        return _apply_payment(card, alert, now)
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
        if "total_limit" in alert:
            card["total_limit"] = alert["total_limit"]
    card.setdefault("tracking_since", alert["occurred_at"])
    card["tracking_since"] = min(card["tracking_since"], alert["occurred_at"])
    card["updated_at"] = now.isoformat()
    return True


def record_card_alert(alert: dict, key: str = IDFC) -> bool:
    def callback(txn):
        doc = card_doc(key)
        snapshot = doc.get(transaction=txn)
        card = copy.deepcopy(snapshot.to_dict()) if snapshot.exists else {}
        before = copy.deepcopy(card)
        created = apply_card_alert(card, alert, datetime.now(IST))
        if card != before:
            txn.set(doc, card)
        return created

    return state.run_transaction(callback)


def load_cards() -> dict[str, dict]:
    """Every card that has a record, by key."""
    cards = {}
    for key in (IDFC, ICICI):
        snapshot = card_doc(key).get()
        if snapshot.exists:
            cards[key] = snapshot.to_dict()
    return cards


def card_for_sender(sender: str) -> str | None:
    """Which card's alerts this sender sends, if it is a configured card sender."""
    sender_lower = (sender or "").lower()
    for key, address in ((IDFC, config.CARD_ALERT_SENDER), (ICICI, config.ICICI_CARD_ALERT_SENDER)):
        if address and address in sender_lower:
            return key
    return None
