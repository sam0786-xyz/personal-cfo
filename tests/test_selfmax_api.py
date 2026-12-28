"""SELFMAX finance summary: service-to-service auth and aggregate-only output."""

import inspect
from datetime import UTC, datetime, timedelta

import pytest

from app import config, security
from app.config import IST
from app.routes.selfmax import build_balance_history, build_finance_summary, finance_summary
from tests.conftest import AUTH_HEADERS

AUDIENCE = "https://cfo.example.com/v1/selfmax"
SELFMAX_SA = "selfmax-app@selfmax-test.iam.gserviceaccount.com"
VALID_TOKEN = "valid-selfmax-id-token"
URL = "/v1/selfmax/finance-summary"
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=IST)


@pytest.fixture
def selfmax_auth(monkeypatch):
    """Configure SELFMAX access and fake Google's ID-token verification.
    Only VALID_TOKEN verifies; ``claims`` controls what it decodes to."""
    monkeypatch.setattr(config, "SELFMAX_AUDIENCE", AUDIENCE)
    monkeypatch.setattr(config, "SELFMAX_SERVICE_ACCOUNT", SELFMAX_SA)
    claims = {"email": SELFMAX_SA, "email_verified": True}

    def fake_verify(token, request, audience):
        if token != VALID_TOKEN or audience != AUDIENCE:
            raise ValueError("invalid token")
        return claims

    monkeypatch.setattr(security.id_token, "verify_oauth2_token", fake_verify)
    return claims


def bearer(token=VALID_TOKEN):
    return {"Authorization": f"Bearer {token}"}


def bank_debit(txn_id, amount, category, when, needs_review=False):
    return {
        "id": txn_id,
        "timestamp": when.isoformat(),
        "action_taken": "BANK_DEBIT",
        "approved_amount": amount,
        "merchant": "SECRET MERCHANT",
        "upi_vpa": "secret.payee@ybl",
        "category": category,
        "needs_review": needs_review,
    }


def seed_wallet(fake_db, transactions):
    fake_db.store["cfo_state/wallet"] = {
        "current_balance": 4200,
        "transactions": transactions,
        "owed_by": {"Ramesh": 500},
    }


class TestAccess:
    def test_refuses_when_not_configured(self, client, fake_db):
        seed_wallet(fake_db, [])
        assert client.get(URL, headers=bearer()).status_code == 503

    def test_requires_bearer_token(self, client, fake_db, selfmax_auth):
        seed_wallet(fake_db, [])
        assert client.get(URL).status_code == 401

    def test_rejects_invalid_token(self, client, fake_db, selfmax_auth):
        seed_wallet(fake_db, [])
        assert client.get(URL, headers=bearer("forged")).status_code == 401

    def test_rejects_dashboard_access_token(self, client, fake_db, selfmax_auth):
        seed_wallet(fake_db, [])
        assert client.get(URL, headers=AUTH_HEADERS).status_code == 401

    def test_rejects_other_service_account(self, client, fake_db, selfmax_auth):
        seed_wallet(fake_db, [])
        selfmax_auth["email"] = "someone-else@other.iam.gserviceaccount.com"
        assert client.get(URL, headers=bearer()).status_code == 403

    def test_rejects_unverified_email(self, client, fake_db, selfmax_auth):
        seed_wallet(fake_db, [])
        selfmax_auth["email_verified"] = False
        assert client.get(URL, headers=bearer()).status_code == 403

    def test_returns_aggregates_only(self, client, fake_db, selfmax_auth):
        now = datetime.now(IST)
        seed_wallet(fake_db, [bank_debit("t1", 300, "Food", now, needs_review=True)])

        response = client.get(URL, headers=bearer())

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {
            "schema_version", "current_balance", "days_left", "month", "spending_by_category",
            "spending_complete", "pending_review_count", "data_updated_at", "card", "cards", "balance_history", "income_received",
            "reimbursements_due", "personal_spending_by_category", "card_payments",
        }
        assert body["card"] is None and body["cards"] == []  # no card alert read yet
        assert body["current_balance"] == 4200
        assert body["spending_by_category"] == {"Food": 300}
        assert body["pending_review_count"] == 1
        for secret in ("SECRET MERCHANT", "secret.payee@ybl", "Ramesh", "t1"):
            assert secret not in response.text


class TestSummary:
    def test_counts_only_this_months_bank_debits(self):
        wallet = {
            "current_balance": 1000,
            "transactions": [
                bank_debit("a", 200, "Food", NOW),
                bank_debit("b", 100, "Food", NOW.replace(day=1, hour=0)),
                bank_debit("c", 50, "Transport", NOW - timedelta(days=3)),
                bank_debit("d", 999, "Food", NOW.replace(day=1, hour=0) - timedelta(seconds=1)),  # last month
                {"id": "e", "timestamp": NOW.isoformat(), "action_taken": "BANK_CREDIT", "funds_added": 5000, "category": "Income"},
                {"id": "f", "timestamp": NOW.isoformat(), "action_taken": "APPROVE_INTENT", "approved_amount": 400, "category": "Food"},
            ],
        }

        summary = build_finance_summary(wallet, NOW)

        assert summary.month == "2026-12"
        assert summary.spending_by_category == {"Food": 300, "Transport": 50}
        assert summary.spending_complete is True

    def test_pending_review_counts_bank_debits_only(self):
        wallet = {
            "current_balance": 1000,
            "transactions": [
                bank_debit("a", 10, "Unknown", NOW, needs_review=True),
                bank_debit("b", 10, "Unknown", NOW - timedelta(days=40), needs_review=True),
                {"id": "c", "timestamp": NOW.isoformat(), "action_taken": "APPROVE_INTENT", "needs_review": True, "category": "Unknown"},
            ],
        }
        assert build_finance_summary(wallet, NOW).pending_review_count == 2

    def test_full_wallet_inside_the_month_is_incomplete(self, monkeypatch):
        monkeypatch.setattr(config, "MAX_WALLET_TRANSACTIONS", 2)
        inside = {"current_balance": 0, "transactions": [bank_debit("a", 1, "Food", NOW), bank_debit("b", 1, "Food", NOW)]}
        reaches_last_month = {
            "current_balance": 0,
            "transactions": [bank_debit("a", 1, "Food", NOW), bank_debit("b", 1, "Food", NOW - timedelta(days=30))],
        }
        assert build_finance_summary(inside, NOW).spending_complete is False
        assert build_finance_summary(reaches_last_month, NOW).spending_complete is True


class TestBalanceHistory:
    def entry(self, when, balance):
        return {"id": when.isoformat(), "timestamp": when.isoformat(), "action_taken": "BANK_DEBIT", "remaining_balance": balance}

    def test_end_of_day_balances_carry_forward(self):
        wallet = {
            "current_balance": 700,
            "transactions": [  # newest first
                self.entry(NOW - timedelta(hours=1), 700),
                self.entry(NOW - timedelta(days=2, hours=1), 900),  # the day's last entry
                self.entry(NOW - timedelta(days=2, hours=3), 950),
                self.entry(NOW - timedelta(days=4), 1000),
            ],
        }
        history = build_balance_history(wallet, NOW, days=6)
        assert [(h.date, h.balance) for h in history] == [
            ("2026-12-11", 1000), ("2026-12-12", 1000), ("2026-12-13", 900), ("2026-12-14", 900), ("2026-12-15", 700),
        ]  # 10 Dec is before the oldest entry: unknown, left out

    def test_today_is_the_current_balance(self):
        wallet = {"current_balance": 1234, "transactions": [self.entry(NOW - timedelta(days=1), 1500)]}
        assert build_balance_history(wallet, NOW, days=3)[-1].balance == 1234
        empty = build_balance_history({"current_balance": 50, "transactions": []}, NOW)
        assert [(h.date, h.balance) for h in empty] == [("2026-12-15", 50)]

    def test_ist_day_boundary(self):
        late = datetime(2026, 12, 14, 23, 30, tzinfo=IST)  # 18:00 UTC: still 14 Dec in India
        wallet = {"current_balance": 10, "transactions": [self.entry(late.astimezone(UTC), 400)]}
        assert build_balance_history(wallet, NOW, days=2)[0].date == "2026-12-14"


def test_summary_handler_runs_in_a_worker_thread():
    # Its reads block; as a coroutine it held the event loop and concurrent calls timed out.
    assert not inspect.iscoroutinefunction(finance_summary)
