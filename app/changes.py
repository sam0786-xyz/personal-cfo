"""Undo for category changes. Each change records what it touched, before and after, under its own ID.
It is undone only while all of that is still as the change left it, so an old Undo button cannot overwrite later work."""

import copy
import uuid

from fastapi import HTTPException

KEPT = 10  # only the newest changes can be undone
FIELDS = (
    "category", "subcategory", "classification_confidence", "classification_source", "classification_reason",
    "needs_review", "expected_back", "reimburses",
)


def _snapshot(wallet: dict) -> dict[str, dict]:
    """What a category change can touch, by kind and ID."""
    return copy.deepcopy({
        "transactions": {t["id"]: {f: t[f] for f in FIELDS if f in t} for t in wallet["transactions"]},
        "reimbursements": wallet.get("reimbursements") or {},
        "merchant_rules": {r["id"]: r for r in wallet.get("merchant_rules") or []},
    })


def record(wallet: dict, apply) -> tuple[dict, str | None]:
    """Run ``apply`` and record what it changed. Returns its result and the change's ID, or None if nothing changed."""
    before = _snapshot(wallet)
    result = apply()
    after = _snapshot(wallet)
    # A missing side is None: the rule or match was added or removed.
    touched = {
        kind: {
            key: {"before": before[kind].get(key), "after": after[kind].get(key)}
            for key in before[kind].keys() | after[kind].keys() if before[kind].get(key) != after[kind].get(key)
        }
        for kind in before
    }
    if not any(touched.values()):
        return result, None
    change = {"id": uuid.uuid4().hex, **touched}
    wallet["changes"] = [change, *(wallet.get("changes") or [])][:KEPT]
    return result, change["id"]


def undo(wallet: dict, change_id: str) -> None:
    """Restore everything the change touched, or raise without changing anything."""
    changes = wallet.get("changes") or []
    change = next((c for c in changes if c["id"] == change_id), None)
    if not change:
        raise HTTPException(409, "This change was already undone, or is too old to undo.")
    now = _snapshot(wallet)
    for kind, current in now.items():
        if any(current.get(key) != sides["after"] for key, sides in change[kind].items()):
            raise HTTPException(409, "Something in this change was updated later. Edit the entry instead.")
    for t in wallet["transactions"]:
        if sides := change["transactions"].get(t["id"]):
            for field in FIELDS:
                t.pop(field, None)
            t.update(sides["before"])
    claims = {**(wallet.get("reimbursements") or {}), **{key: s["before"] for key, s in change["reimbursements"].items()}}
    wallet["reimbursements"] = {key: c for key, c in claims.items() if c}
    rules = {**now["merchant_rules"], **{key: s["before"] for key, s in change["merchant_rules"].items()}}
    wallet["merchant_rules"] = [r for r in rules.values() if r]
    wallet["changes"] = [c for c in changes if c["id"] != change_id]
