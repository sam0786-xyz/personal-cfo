"""Read-only finance summary for SELFMAX.

Exposes aggregates only: no individual transactions, payees, UPI IDs, debts, or card merchants.
"""

from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app import card, config, security, state
from app.config import IST
from app.normalization import get_transaction_amount

router = APIRouter()

SUMMARY_SCHEMA_VERSION = 1


class CardSummary(BaseModel):
    """Credit card totals from purchase alerts (see app/card.py). Card purchases are not in spending_by_category."""

    available_limit: int  # from the newest alert
    available_limit_at: str  # when that alert's purchase happened
    spent_this_month: int  # card purchases this month, rounded to rupees
    tracking_since: str  # the oldest purchase alert seen: earlier purchases are unknown


class FinanceSummary(BaseModel):
    schema_version: int
    current_balance: int
    days_left: int
    month: str  # YYYY-MM, in IST
    spending_by_category: dict[str, int]
    spending_complete: bool  # False if the wallet no longer holds every transaction from this month
    pending_review_count: int
    data_updated_at: str | None
    card: CardSummary | None = None  # None until a card alert has been read


def build_card_summary(card_state: dict | None, now: datetime) -> CardSummary | None:
    if not card_state or card_state.get("available_limit") is None:
        return None
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    spent = sum(p["amount"] for p in card_state.get("purchases", []) if datetime.fromisoformat(p["occurred_at"]) >= month_start)
    return CardSummary(
        available_limit=card_state["available_limit"],
        available_limit_at=card_state["available_limit_at"],
        spent_this_month=round(spent),
        tracking_since=card_state["tracking_since"],
    )


def build_finance_summary(wallet: dict, now: datetime, card_state: dict | None = None) -> FinanceSummary:
    """Spending counts bank-synced debits only (the ground truth), not voice intents."""
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    transactions = wallet["transactions"]

    spending: dict[str, int] = {}
    for txn in transactions:
        if txn.get("action_taken") == "BANK_DEBIT" and datetime.fromisoformat(txn["timestamp"]) >= month_start:
            spending[txn["category"]] = spending.get(txn["category"], 0) + get_transaction_amount(txn)

    # The wallet keeps only the newest MAX_WALLET_TRANSACTIONS (newest first). If it is
    # full, this month is complete only if the oldest kept entry predates the month.
    complete = len(transactions) < config.MAX_WALLET_TRANSACTIONS
    if not complete:
        oldest = transactions[-1].get("timestamp")
        complete = bool(oldest) and datetime.fromisoformat(oldest) < month_start

    return FinanceSummary(
        schema_version=SUMMARY_SCHEMA_VERSION,
        current_balance=wallet["current_balance"],
        days_left=config.days_until_target(),
        month=now.strftime("%Y-%m"),
        spending_by_category=spending,
        spending_complete=complete,
        pending_review_count=sum(1 for t in transactions if t.get("needs_review") and t.get("action_taken") == "BANK_DEBIT"),
        data_updated_at=wallet.get("updated_at"),
        card=build_card_summary(card_state, now),
    )


@router.get("/v1/selfmax/finance-summary", response_model=FinanceSummary)
async def finance_summary(request: Request):
    security.require_selfmax_caller(request)
    return build_finance_summary(state.load_state(), datetime.now(IST), card.load_card())
