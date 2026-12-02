"""Gmail history processing: bank emails Gemini cannot parse are retried, not dropped."""

import base64

import pytest

from app import config, gmail_pipeline, llm, state

BANK_EMAIL = "INR 27.00 debited from A/c XX0000 via UPI to ACME STORE. UPI Ref 000000000000."
PARSED = {"amount": 27, "type": "DEBIT", "merchant": "ACME STORE", "channel": "UPI", "txn_ref": "000000000000"}


class _Call:
    def __init__(self, result):
        self._result = result

    def execute(self):
        return self._result


class FakeGmail:
    """Just enough of the Gmail API client: history().list() and messages().get()."""

    def __init__(self, messages, history_ids=()):
        self.messages_by_id = messages
        self.history_ids = list(history_ids)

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
            "payload": {
                "headers": [{"name": "From", "value": sender}, {"name": "Subject", "value": subject}],
                "mimeType": "text/plain",
                "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()},
            }
        })


def bank_message():
    return (config.BANK_ALERT_SENDER, "Transaction alert: INR debited", BANK_EMAIL)


@pytest.fixture
def gmail(fake_db, monkeypatch):
    fake_db.store["cfo_state/wallet"] = {"current_balance": 1000, "transactions": [], "owed_by": {}}
    state.save_gmail_sync_state({**state.DEFAULT_SYNC_STATE, "last_history_id": "100"})
    service = FakeGmail({"bank-1": bank_message(), "news-1": ("news@example.com", "Weekly digest", "hello")})
    monkeypatch.setattr(gmail_pipeline, "get_gmail_service", lambda: service)
    return service


def set_parser(monkeypatch, result):
    monkeypatch.setattr(llm, "parse_bank_email", lambda body: result)


def wallet(fake_db):
    return fake_db.store["cfo_state/wallet"]


def test_unparsed_bank_email_is_kept_for_retry(gmail, fake_db, monkeypatch):
    set_parser(monkeypatch, None)  # Gemini failure
    gmail.history_ids = ["bank-1", "news-1"]

    result = gmail_pipeline.process_history_update("101")

    sync = state.get_gmail_sync_state()
    assert result["pending"] == 1
    assert sync["pending_message_ids"] == ["bank-1"]
    assert sync["processed_message_ids"] == ["news-1"]
    assert sync["last_history_id"] == "101"  # cursor still advances
    assert wallet(fake_db)["current_balance"] == 1000


def test_pending_email_is_recorded_on_the_next_notification(gmail, fake_db, monkeypatch):
    set_parser(monkeypatch, None)
    gmail.history_ids = ["bank-1"]
    gmail_pipeline.process_history_update("101")

    set_parser(monkeypatch, PARSED)  # Gemini recovered
    gmail.history_ids = []  # the next notification is for unrelated mail
    result = gmail_pipeline.process_history_update("102")

    sync = state.get_gmail_sync_state()
    assert result["processed"] == 1
    assert sync["pending_message_ids"] == []
    assert "bank-1" in sync["processed_message_ids"]
    assert wallet(fake_db)["current_balance"] == 973


def test_email_in_both_pending_and_history_is_processed_once(gmail, fake_db, monkeypatch):
    state.merge_gmail_sync_state("100", [], 0, ["bank-1"])
    set_parser(monkeypatch, PARSED)
    gmail.history_ids = ["bank-1"]

    result = gmail_pipeline.process_history_update("101")

    assert result["processed"] == 1
    assert wallet(fake_db)["current_balance"] == 973


def test_processed_email_is_not_retried(gmail, fake_db, monkeypatch):
    set_parser(monkeypatch, PARSED)
    gmail.history_ids = ["bank-1"]
    gmail_pipeline.process_history_update("101")

    set_parser(monkeypatch, None)
    gmail_pipeline.process_history_update("102")  # same message reported again

    assert state.get_gmail_sync_state()["pending_message_ids"] == []
    assert wallet(fake_db)["current_balance"] == 973


def test_pending_list_is_capped(fake_db, monkeypatch):
    monkeypatch.setattr(config, "MAX_PENDING_MESSAGE_IDS", 2)
    state.merge_gmail_sync_state("h1", [], 0, ["m1", "m2", "m3"])
    assert state.get_gmail_sync_state()["pending_message_ids"] == ["m2", "m3"]
