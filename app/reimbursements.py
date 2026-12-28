"""A reimbursement links existing bank movements. It never changes cash."""

from fastapi import HTTPException

from app.normalization import get_transaction_amount

ADVANCE = "Paid for Family"
REPAYMENT = "Reimbursement"
ONE_OFF = {ADVANCE, REPAYMENT, "Family Transfer", "Gift", "Loan", "Investment", "Own Transfer"}
NON_SPEND = {"Transfer", "Family Transfer", "Own Transfer", "Investment", "Loan", "Credit Card Bill"}


def spending(tx: dict) -> int:
    if tx.get("action_taken") != "BANK_DEBIT" or tx.get("category") in NON_SPEND:
        return 0
    return get_transaction_amount(tx) - tx.get("expected_back", 0)


def remaining(claim: dict) -> int:
    return claim["amount"] - sum(claim["payments"].values())


def reconcile(wallet: dict, tx: dict, category: str, person: str, expected: int | None, link: str) -> None:
    claims = wallet.setdefault("reimbursements", {})
    key = tx["id"]
    amount = get_transaction_amount(tx)
    credit = tx.get("action_taken") == "BANK_CREDIT"
    if not credit and tx.get("action_taken") != "BANK_DEBIT":
        raise HTTPException(422, "Choose a bank transaction.")
    if credit and category not in {"Income", "Refund", "Transfer", "Unknown", *ONE_OFF - {ADVANCE}}:
        raise HTTPException(422, "Choose a category for money received.")
    if not credit and category in {REPAYMENT, "Income", "Refund"}:
        raise HTTPException(422, "Choose a category for money sent.")
    if key in claims:
        if claims[key]["payments"] and category != ADVANCE:
            raise HTTPException(409, "Unlink its repayments first.")
        if category != ADVANCE:
            del claims[key]
    if old := tx.pop("reimburses", None):
        claims[old]["payments"].pop(key)
    tx.pop("expected_back", None)
    if category == ADVANCE:
        expected = amount if expected is None else expected
        if not person or not 0 < expected <= amount:
            raise HTTPException(422, "Give a name and the share to recover, up to the original payment.")
        payments = claims.get(key, {}).get("payments", {})
        if sum(payments.values()) > expected:
            raise HTTPException(409, "Already repaid more than this amount.")
        claims[key] = {"person": person, "amount": expected, "timestamp": tx["timestamp"], "payments": payments}
        tx["expected_back"] = expected
    if category == REPAYMENT:
        claim = claims.get(link)
        if not claim or not 0 < amount <= remaining(claim):
            raise HTTPException(422, "Choose an open payment with enough outstanding.")
        claim["payments"][key] = amount
        tx["reimburses"] = link
