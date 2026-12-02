"""Read-only finance summary for SELFMAX.

Exposes aggregates only: no individual transactions, payees, UPI IDs, or debts.
"""

from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app import config, security, state
from app.config import IST
from app.normalization import get_transaction_amount

router = APIRouter()

SUMMARY_SCHEMA_VERSION = 1


class FinanceSummary(BaseModel):
    schema_version: int
    current_balance: int
    days_left: int
    month: str  # YYYY-MM, in IST
    spending_by_category: dict[str, int]
    spending_complete: bool  # False if the wallet no longer holds every transaction from this month
    pending_review_count: int
    data_updated_at: str | None


def build_finance_summary(wallet: dict, now: datetime) -> FinanceSummary:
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
    )


@router.get("/v1/selfmax/finance-summary", response_model=FinanceSummary)
async def finance_summary(request: Request):
    security.require_selfmax_caller(request)
    return build_finance_summary(state.load_state(), datetime.now(IST))
