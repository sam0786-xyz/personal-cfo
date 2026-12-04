"""Remove bank transactions recorded more than once, and undo their effect on the balance.

    uv run python scripts/remove_duplicate_transactions.py [--yes]

Before the duplicate check in apply_bank_transaction, concurrent Gmail
notifications could record one bank email several times. Rows with the same
bank reference, direction and amount are one transaction: the oldest is kept,
the others are removed from the wallet and the ledger, and the balance is
corrected. Without --yes it only lists them. Runs with your own Google
credentials (gcloud auth application-default login).
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from app import state  # noqa: E402


def _amount(t: dict) -> int:
    return int(t.get("approved_amount") or 0) if t.get("action_taken") == "BANK_DEBIT" else int(t.get("funds_added") or 0)


def duplicates(transactions: list[dict]) -> list[dict]:
    """Every row after the oldest of its (reference, direction, amount) group."""
    seen: set[tuple] = set()
    extra = []
    for t in sorted(transactions, key=lambda t: t.get("timestamp", "")):
        if t.get("source") != "GMAIL_SYNC" or not t.get("txn_ref"):
            continue
        key = (t["txn_ref"], t.get("action_taken"), _amount(t))
        if key in seen:
            extra.append(t)
        seen.add(key)
    return extra


def balance_correction(extra: list[dict]) -> int:
    return sum(_amount(t) if t.get("action_taken") == "BANK_DEBIT" else -_amount(t) for t in extra)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--yes", action="store_true", help="remove them; without it, only list them")
    args = parser.parse_args()

    def callback(txn):
        doc = state.wallet_doc()
        wallet = doc.get(transaction=txn).to_dict() or {}
        extra = duplicates(wallet.get("transactions", []))
        correction = balance_correction(extra)
        for t in extra:
            print(f"  {t['timestamp'][:19]}  {t['action_taken']}  ₹{_amount(t)}  ref …{t['txn_ref'][-4:]}")
        balance = wallet.get("current_balance", 0)
        print(f"{len(extra)} duplicates. Balance ₹{balance} -> ₹{balance + correction}.")
        if args.yes and extra:
            ids = {t["id"] for t in extra}
            wallet["transactions"] = [t for t in wallet["transactions"] if t.get("id") not in ids]
            wallet["current_balance"] = balance + correction
            txn.set(doc, wallet)
            for t in extra:
                txn.delete(state.ledger_collection().document(t["id"]))
        return extra

    extra = state.run_transaction(callback)
    print("Removed." if args.yes and extra else "Nothing changed. Add --yes to remove them.")


if __name__ == "__main__":
    main()
