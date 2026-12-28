"""Undoing a category change: only while everything it touched is still as it left it."""

import copy

import pytest

from tests.conftest import AUTH_HEADERS
from tests.test_api import review_transaction, seed_wallet


@pytest.fixture
def api(client, fake_db):
    credit = {**review_transaction("credit", "aunt@upi"), "action_taken": "BANK_CREDIT", "direction": "INBOUND",
              "approved_amount": 0, "funds_added": 100}
    seed_wallet(fake_db, transactions=[
        review_transaction("a"), review_transaction("b"), review_transaction("other", "shop@upi"), credit,
    ])

    class Api:
        def sort(self, key, category, **fields):
            result = client.post(f"/transactions/{key}/classify", headers=AUTH_HEADERS, json={"category": category, **fields})
            assert result.status_code == 200
            return result.json()

        def undo(self, change_id):
            return client.post(f"/transactions/changes/{change_id}/undo", headers=AUTH_HEADERS)

        def wallet(self):
            wallet = copy.deepcopy(fake_db.store["cfo_state/wallet"])
            return {k: wallet.get(k) or [] for k in ("transactions", "merchant_rules")} | {"claims": wallet.get("reimbursements") or {}}

        def add(self, transaction):
            fake_db.store["cfo_state/wallet"]["transactions"].append(transaction)

    api = Api()
    api.sort("other", "Unknown")  # saves the wallet once, so later comparisons are like for like
    return api


def test_undo_restores_every_entry_and_the_rule(api):
    before = api.wallet()
    result = api.sort("a", "Food", always_apply=True)
    assert result["reclassified"] == 1 and api.wallet()["merchant_rules"]
    assert api.undo(result["change_id"]).status_code == 200
    assert api.wallet() == before
    assert api.undo(result["change_id"]).status_code == 409  # only once


def test_changes_from_two_devices_undo_separately(api):
    phone = api.sort("a", "Food", always_apply=True)["change_id"]
    laptop = api.sort("other", "Transport")["change_id"]
    assert api.undo(phone).status_code == 200
    categories = {t["id"]: t["category"] for t in api.wallet()["transactions"]}
    assert (categories["a"], categories["b"], categories["other"]) == ("Unknown", "Unknown", "Transport")
    assert api.undo(laptop).status_code == 200


def test_undo_restores_a_replaced_rule(api):
    api.sort("a", "Food", always_apply=True)
    before = api.wallet()
    change = api.sort("a", "Shopping", always_apply=True)["change_id"]
    assert api.undo(change).status_code == 200
    assert api.wallet() == before


@pytest.mark.parametrize("later", ["entry", "sibling", "rule"])
def test_undo_refuses_after_a_later_change(api, later):
    change = api.sort("a", "Food", always_apply=True)["change_id"]
    if later == "rule":
        api.sort("other", "Unknown")
        from app import state
        from app.classification import bump_rule_usage
        state.mutate_state(lambda s: bump_rule_usage(s, s["merchant_rules"][0]["id"]))  # it sorted a newer payment
    else:
        api.sort("a" if later == "entry" else "b", "Shopping")
    before = api.wallet()
    assert api.undo(change).status_code == 409
    assert api.wallet() == before


def test_undo_covers_reimbursement_matches(api):
    advance = api.sort("a", "Paid for Family", person="Aunt", expected_back=100)["change_id"]
    before = api.wallet()
    match = api.sort("credit", "Reimbursement", reimburses="a")["change_id"]
    assert api.undo(advance).status_code == 409  # a repayment is matched to it now
    assert api.undo(match).status_code == 200
    assert api.wallet() == before
    assert api.undo(advance).status_code == 200 and api.wallet()["claims"] == {}


def test_only_the_latest_changes_are_kept(api):
    first = api.sort("a", "Food")["change_id"]
    for i in range(10):
        api.sort("other", ["Food", "Transport"][i % 2])
    assert api.undo(first).status_code == 409


def test_undo_needs_the_access_token(client, fake_db):
    seed_wallet(fake_db)
    assert client.post("/transactions/changes/x/undo").status_code == 401
