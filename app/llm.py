"""OpenRouter structured extraction, classification and voice decisions."""

import json
import logging

import httpx
from pydantic import BaseModel

from app import config

logger = logging.getLogger("personal-cfo")


def get_client():
    if not config.OPENROUTER_API_KEY:
        return None
    return httpx.Client(headers={"Authorization": f"Bearer {config.OPENROUTER_API_KEY}"}, timeout=45)


def _json_schema(schema: type[BaseModel]) -> dict:
    """The model's schema with every field required: it leaves out fields that have a default."""
    result = schema.model_json_schema()
    for part in (result, *result.get("$defs", {}).values()):
        if "properties" in part:
            part["required"] = list(part["properties"])
    return result


def _structured(client, system: str, prompt: str, schema: type[BaseModel]) -> dict:
    with client:
        response = client.post("https://openrouter.ai/api/v1/chat/completions", json={
            "model": config.OPENROUTER_MODEL,
            "max_tokens": 2048,  # includes thinking tokens
            "reasoning": {"effort": "low"},  # extraction and classification; thinking is billed as output
            "provider": {"require_parameters": True, "data_collection": "deny", "allow_fallbacks": False, "zdr": True},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": _json_schema(schema), "strict": False},
            },
        })
        response.raise_for_status()
        choice = response.json()["choices"][0]
        if choice.get("finish_reason") != "stop":
            raise ValueError("Incomplete model response")
        return schema.model_validate_json(choice["message"]["content"]).model_dump()


class BankTransaction(BaseModel):
    amount: int
    type: str       # DEBIT or CREDIT
    merchant: str
    channel: str    # UPI, NEFT, IMPS, ATM, CARD, AUTO_DEBIT, OTHER
    txn_ref: str
    payee_raw: str = ""
    payee_normalized: str = ""
    upi_vpa: str = ""
    upi_handle: str = ""
    direction: str = ""  # OUTBOUND or INBOUND


class TransactionClassification(BaseModel):
    category: str
    subcategory: str = ""
    confidence: float
    reason: str


class AgentDecision(BaseModel):
    message: str
    action_taken: str
    expense_deducted: int
    funds_added: int
    new_target_balance: int
    person_name: str


BANK_PARSER_PROMPT = (
    "You are a bank transaction data extractor. Extract EXACTLY the following from this bank email:\n"
    "- amount: The exact rupee amount as an integer (no decimals, no commas)\n"
    "- type: 'DEBIT' if money was taken out, 'CREDIT' if money was received/added\n"
    "- merchant: The merchant, beneficiary, or sender name\n"
    "- channel: The payment channel — one of: UPI, NEFT, IMPS, ATM, CARD, AUTO_DEBIT, OTHER\n"
    "- txn_ref: The transaction reference number if present, otherwise empty string\n"
    "- payee_raw: For UPI, the raw payee/payer line exactly as present; otherwise merchant\n"
    "- payee_normalized: Lowercase simplified payee name without bank boilerplate\n"
    "- upi_vpa: UPI ID/VPA if present (example: vendor@oksbi), otherwise empty string\n"
    "- upi_handle: UPI handle/provider beginning with @ if present (example: @oksbi), otherwise empty string\n"
    "- direction: OUTBOUND for debits, INBOUND for credits\n\n"
    "Output ONLY the structured JSON. Do NOT hallucinate amounts, VPAs, or payees. Extract only text present in the email."
)


def parse_bank_email(body_text: str) -> dict | None:
    """Extract structured transaction data from a (pre-sanitized) bank email."""
    client = get_client()
    if client is None:
        logger.error("OpenRouter client not configured.")
        return None
    try:
        return _structured(client, BANK_PARSER_PROMPT, body_text, BankTransaction)
    except Exception as error:
        logger.error("Bank email parsing failed: %s", type(error).__name__)
        return None


def classify_structured_transaction(sanitized_payload: dict, categories: set[str]) -> dict | None:
    """LLM fallback classifier. Receives only structured fields — never raw
    email text — and returns None below the confidence threshold so the
    transaction lands in the human review queue instead."""
    client = get_client()
    if client is None:
        return None
    system_prompt = (
        "Classify this Indian payment transaction. Use only the provided structured fields. "
        "Do not infer from location, calendar, screenshots, or any unavailable context. "
        f"Category must be one of: {', '.join(sorted(categories))}. "
        "For generic person-to-person UPI or ambiguous QR payments, choose Unknown or Transfer; never force Food/Shopping. "
        "If a known brand has multiple meanings, such as Uber rides vs Uber Eats, use the food/ride words in the structured fields. "
        "Set confidence below 0.78 when the fields are not enough; those will go to user review."
    )
    try:
        return _structured(client, system_prompt, json.dumps(sanitized_payload), TransactionClassification)
    except Exception as error:
        logger.warning("Classification skipped: %s", type(error).__name__)
        return None


def run_agent_decision(prompt_text: str, system_instruction: str) -> dict:
    """Run the CFO agent prompt and return the structured decision."""
    client = get_client()
    if client is None:
        raise RuntimeError("OPENROUTER_API_KEY is not configured.")
    try:
        return _structured(client, system_instruction, prompt_text, AgentDecision)
    except Exception:
        raise RuntimeError("OpenRouter could not complete the decision.") from None
