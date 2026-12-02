"""Every Gemini call uses the configured model with low thinking (thinking tokens are billed as output)."""

import json

import pytest
from google.genai import types

from app import config, llm


class FakeModels:
    def __init__(self):
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        return type("Response", (), {"text": json.dumps({})})()


@pytest.fixture
def fake_models(monkeypatch):
    models = FakeModels()
    monkeypatch.setattr(llm, "get_client", lambda: type("Client", (), {"models": models})())
    return models


def test_all_calls_use_configured_model_and_low_thinking(fake_models):
    llm.parse_bank_email("Rs 340 debited")
    llm.classify_structured_transaction({"merchant": "x"}, {"Food", "Unknown"})
    llm.run_agent_decision("can I spend 300 on food", "system prompt")

    assert len(fake_models.calls) == 3
    for call in fake_models.calls:
        assert call["model"] == config.GEMINI_MODEL
        assert call["config"].thinking_config.thinking_level == types.ThinkingLevel.LOW
