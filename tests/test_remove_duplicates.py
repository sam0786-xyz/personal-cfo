import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "remove_duplicate_transactions", Path(__file__).parents[1] / "scripts" / "remove_duplicate_transactions.py"
)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


def row(id, at, ref, action="BANK_DEBIT", amount=50):
    money = {"approved_amount": amount} if action == "BANK_DEBIT" else {"funds_added": amount}
    at = f"2026-01-05T10:00:{at:02d}+05:30"
    return {"id": id, "timestamp": at, "txn_ref": ref, "action_taken": action, "source": "GMAIL_SYNC", **money}


def test_keeps_the_oldest_of_each_group_and_undoes_the_rest():
    rows = [
        row("c", 9, "r1"),
        row("a", 1, "r1"),
        row("b", 5, "r1"),
        row("d", 2, "r2", amount=180),
        row("e", 3, "r2", amount=180),
        row("f", 4, "r1", action="BANK_CREDIT"),  # a reversal: kept
        row("g", 6, ""),  # no reference: kept
        row("h", 7, ""),
    ]
    extra = script.duplicates(rows)

    assert sorted(t["id"] for t in extra) == ["b", "c", "e"]
    assert script.balance_correction(extra) == 50 + 50 + 180
