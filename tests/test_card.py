"""Credit card purchase alerts: read with a fixed pattern, kept apart from the wallet.
Every name, number and amount here is made up."""

import base64
from datetime import datetime

import pytest

from app import card, config, gmail_pipeline, state
from app.config import IST
from app.routes.selfmax import build_card_summary

SENDER = "noreply@cards.example.com"
SUBJECT = "Debit Alert: Your EXAMPLE BANK Credit Card"


def alert_body(amount="120.00", merchant="ACME TEA STALL", when="05 JAN 2026 at 10:15 AM", available="7340"):
    return (
        "Dear Cardmember, Your transaction was successful! "
        f"INR {amount} was spent using your EXAMPLE BANK Credit Card ending XX0000 at {merchant} on {when}. "
        f"Available Limit: INR {available} Also, enjoy Zero Forex Markup on all international transactions on Credit Card. "
        "Didn't make this transaction? To block your card, SMS CCBLOCK 0000 to 0000000."
    )


def test_parses_a_purchase_alert():
    assert card.parse_card_alert(alert_body(amount="1,250.50")) == {
        "kind": "purchase",
        "amount": 1250.5,
        "merchant": "ACME TEA STALL",
        "occurred_at": "2026-01-05T10:15:00+05:30",
        "available_limit": 7340,
    }


def test_parses_html_text_with_line_breaks():
    body = alert_body().replace(" was spent", "\n was spent").replace("Available Limit:", "\n\nAvailable Limit:")
    assert card.parse_card_alert(body)["available_limit"] == 7340


@pytest.mark.parametrize("body", ["Your statement is ready. Total amount due: INR 900", alert_body(available="").replace("INR ", "", 2)])
def test_unrecognised_wording_is_not_parsed(body):
    assert card.parse_card_alert(body) is None


@pytest.mark.parametrize(
    "subject,allowed",
    [
        (SUBJECT, True),
        ("Your EXAMPLE BANK Credit Card statement", False),
        ("OTP for your Credit Card debit alert", False),
        ("Your Fixed Deposit has been opened", False),
    ],
)
def test_subject_gate(subject, allowed):
    assert card.is_card_alert_subject(subject) is allowed


# --- ICICI card: made-up numbers, card XX0000 ---

ICICI_SENDER = "credit_cards@bank.example.com"
ICICI_SUBJECT = "Transaction alert for your EXAMPLE Bank Credit Card"


def icici_purchase(amount="120.50", when="Jan 05, 2026 at 08:15:00", merchant="ACME STORE PRIV", available="7,340.00"):
    return (
        f"Dear Customer, Your ICICI Bank Credit Card XX0000 has been used for a transaction of INR {amount} on {when}. "
        f"Info: {merchant}. The Available Credit Limit on your card is INR {available} and Total Credit Limit is "
        "INR 1,00,000.00. The above limits are a total of the limits of all the Credit Cards issued to the primary card holder. "
        "Never share your OTP, URN, CVV or passwords with anyone."
    )


ICICI_PAYMENT = (
    "Dear Customer, Greetings from ICICI Bank! We have received payment of INR 2,345.00 on your ICICI Bank Credit Card "
    "account 0000 XXXX XXXX 0000 on 30-Dec-2025. Looking forward to more opportunities to be of service to you."
)


def test_parses_an_icici_purchase_and_reads_pm_from_when_the_email_arrived():
    evening = datetime(2026, 1, 5, 20, 16, tzinfo=IST)
    assert card.parse_icici_email(icici_purchase(), evening) == {
        "kind": "purchase",
        "amount": 120.5,
        "merchant": "ACME STORE PRIV",
        "occurred_at": "2026-01-05T20:15:00+05:30",
        "available_limit": 7340,
        "total_limit": 100000,
    }


@pytest.mark.parametrize(
    "when, received, occurred",
    [
        ("Jan 05, 2026 at 08:15:00", datetime(2026, 1, 5, 8, 16, tzinfo=IST), "2026-01-05T08:15:00+05:30"),  # morning
        ("Jan 05, 2026 at 08:15:00", None, "2026-01-05T08:15:00+05:30"),  # arrival unknown
        ("Jan 05, 2026 at 14:15:00", datetime(2026, 1, 5, 14, 16, tzinfo=IST), "2026-01-05T14:15:00+05:30"),  # a 24-hour time
    ],
)
def test_icici_time_of_day(when, received, occurred):
    assert card.parse_icici_email(icici_purchase(when=when), received)["occurred_at"] == occurred


def test_parses_an_icici_bill_payment():
    assert card.parse_icici_email(ICICI_PAYMENT, None) == {"kind": "payment", "amount": 2345.0, "paid_on": "2025-12-30"}
    wrapped = ICICI_PAYMENT.replace("30-Dec-2025", "30-\nDec-2025")  # a line break inside the date
    assert card.parse_icici_email(wrapped, None)["paid_on"] == "2025-12-30"


def test_icici_email_that_matches_nothing():
    assert card.parse_icici_email("Your ICICI Bank Credit Card statement is ready.", None) is None


@pytest.mark.parametrize(
    "subject, allowed",
    [
        (ICICI_SUBJECT, True),
        ("Payment received on your EXAMPLE Bank Credit Card", True),
        ("OTP for your EXAMPLE Bank Credit Card transaction", False),
        ("Pre-approved personal loan for you", False),
    ],
)
def test_icici_subject_gate(subject, allowed):
    assert card.is_card_alert_subject(subject, card.ICICI) is allowed


def test_payments_are_recorded_once_and_reported():
    record: dict = {}
    now = datetime(2026, 1, 6, tzinfo=IST)
    card.apply_card_alert(record, card.parse_icici_email(icici_purchase(), None), now)
    payment = card.parse_icici_email(ICICI_PAYMENT, None)
    assert card.apply_card_alert(record, payment, now) is True
    assert card.apply_card_alert(record, payment, now) is False
    summary = build_card_summary(record, datetime(2026, 1, 6, 12, tzinfo=IST), card.ICICI)
    assert (summary.key, summary.total_limit, summary.last_payment_on, summary.last_payment_amount) == ("icici", 100000, "2025-12-30", 2345)
    assert summary.spent_this_month == 120


def test_records_once_and_keeps_the_newest_limit():
    now = datetime(2026, 12, 3, tzinfo=IST)
    record: dict = {}
    later = card.parse_card_alert(alert_body(when="06 JAN 2026 at 09:00 AM", available="7100"))
    earlier = card.parse_card_alert(alert_body())
    assert card.apply_card_alert(record, later, now) is True
    assert card.apply_card_alert(record, earlier, now) is True  # arrived late: limit stays at the newer alert's
    assert card.apply_card_alert(record, earlier, now) is False  # same alert again
    assert (record["available_limit"], record["tracking_since"]) == (7100, "2026-01-05T10:15:00+05:30")
    assert [p["amount"] for p in record["purchases"]] == [120.0, 120.0]


def test_card_summary_counts_this_months_purchases():
    record: dict = {}
    for when in ("28 NOV 2026 at 10:00 AM", "02 DEC 2026 at 11:40 AM", "03 DEC 2026 at 08:00 AM"):
        card.apply_card_alert(record, card.parse_card_alert(alert_body(when=when, amount="100.40")), datetime.now(IST))
    summary = build_card_summary(record, datetime(2026, 12, 3, 12, tzinfo=IST))
    assert (summary.spent_this_month, summary.available_limit) == (201, 7340)
    assert build_card_summary(None, datetime.now(IST)) is None


class _Call:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class FakeGmail:
    def __init__(self, messages):
        self.messages_by_id, self.history_ids = messages, list(messages)

    def users(self):
        return self

    def history(self):
        return self

    def list(self, **kwargs):
        return _Call({"history": [{"messagesAdded": [{"message": {"id": i}} for i in self.history_ids]}]})

    def messages(self):
        return self

    def get(self, userId, id, format, **kwargs):
        sender, subject, body = self.messages_by_id[id]
        return _Call({
            "internalDate": str(int(datetime(2026, 1, 5, 20, 16, tzinfo=IST).timestamp() * 1000)),
            "payload": {
                "headers": [{"name": "From", "value": sender}, {"name": "Subject", "value": subject}],
                "mimeType": "text/plain",
                "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()},
            }
        })


@pytest.fixture
def mailbox(fake_db, monkeypatch):
    fake_db.store["cfo_state/wallet"] = {"current_balance": 1000, "transactions": [], "owed_by": {}}
    state.save_gmail_sync_state({**state.DEFAULT_SYNC_STATE, "last_history_id": "100"})
    monkeypatch.setattr(config, "CARD_ALERT_SENDER", SENDER)

    def use(messages):
        monkeypatch.setattr(gmail_pipeline, "get_gmail_service", lambda: FakeGmail(messages))

    return use


def test_card_alert_is_stored_apart_from_the_wallet(mailbox, fake_db):
    mailbox({
        "card-1": (f"Example Bank <{SENDER}>", SUBJECT, alert_body()),
        "card-2": (SENDER, "Your Fixed Deposit has been opened", "INR 10000 was spent"),
        "card-3": (SENDER, SUBJECT, "A new format we have not seen"),
    })

    result = gmail_pipeline.process_history_update("101")

    assert (result["processed"], result["pending"]) == (1, 0)
    assert fake_db.store["cfo_state/card"]["available_limit"] == 7340
    assert fake_db.store["cfo_state/wallet"]["current_balance"] == 1000
    assert state.get_gmail_sync_state()["processed_message_ids"] == ["card-1", "card-2", "card-3"]


def test_card_alerts_are_ignored_until_the_sender_is_configured(mailbox, fake_db, monkeypatch):
    monkeypatch.setattr(config, "CARD_ALERT_SENDER", "")
    mailbox({"card-1": (SENDER, SUBJECT, alert_body())})
    gmail_pipeline.process_history_update("101")
    assert "cfo_state/card" not in fake_db.store


def test_icici_emails_go_to_their_own_card(mailbox, fake_db, monkeypatch):
    monkeypatch.setattr(config, "ICICI_CARD_ALERT_SENDER", ICICI_SENDER)
    mailbox({
        "icici-1": (f"EXAMPLE Bank <{ICICI_SENDER}>", ICICI_SUBJECT, icici_purchase()),
        "icici-2": (ICICI_SENDER, "Payment received on your EXAMPLE Bank Credit Card", ICICI_PAYMENT),
        "idfc-1": (SENDER, SUBJECT, alert_body()),
    })

    result = gmail_pipeline.process_history_update("101")

    assert result["processed"] == 3
    icici = fake_db.store["cfo_state/card_icici"]
    assert (icici["available_limit"], icici["total_limit"], icici["available_limit_at"]) == (7340, 100000, "2026-01-05T20:15:00+05:30")
    assert icici["payments"][0]["amount"] == 2345.0
    assert fake_db.store["cfo_state/card"]["available_limit"] == 7340  # the IDFC card, unchanged by ICICI mail
    assert fake_db.store["cfo_state/wallet"]["current_balance"] == 1000
