"""All CFO calls use the configured OpenRouter model and validate the response."""

import json

import httpx

from app import config, llm


def test_configured_model_and_private_routing(monkeypatch):
    calls = []
    outputs = [
        dict(amount=340, type="DEBIT", merchant="Shop", channel="CARD", txn_ref="abc"),
        dict(category="Food", confidence=0.9, reason="Meal"),
        dict(message="Recorded", action_taken="none", expense_deducted=0, funds_added=0, new_target_balance=0, person_name=""),
    ]

    def respond(request):
        assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
        calls.append(json.loads(request.content))
        message = {"content": json.dumps(outputs[len(calls) - 1])}
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm, "get_client", lambda: httpx.Client(transport=httpx.MockTransport(respond)))
    assert llm.parse_bank_email("Rs 340 debited")["amount"] == 340
    assert llm.classify_structured_transaction({"merchant": "x"}, {"Food", "Unknown"})["category"] == "Food"
    assert llm.run_agent_decision("can I spend 300 on food", "system prompt") == outputs[2]
    assert len(calls) == 3
    for call in calls:
        assert call["model"] == config.OPENROUTER_MODEL
        assert call["provider"]["zdr"] and call["provider"]["data_collection"] == "deny"
        assert call["response_format"]["type"] == "json_schema"
        schema = call["response_format"]["json_schema"]["schema"]
        assert schema["required"] == list(schema["properties"])  # or the model leaves out fields with a default
        assert call["reasoning"] == {"effort": "low"}


def test_invalid_output_goes_to_review(monkeypatch):
    def invalid(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]})

    monkeypatch.setattr(llm, "get_client", lambda: httpx.Client(transport=httpx.MockTransport(invalid)))
    assert llm.parse_bank_email("Rs 340") is None
    assert llm.classify_structured_transaction({}, {"Food"}) is None
