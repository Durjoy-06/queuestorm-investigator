from typing import Dict, List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


# ---------------------------------------------------------------------------
# Enum constants
# ---------------------------------------------------------------------------

VALID_CASE_TYPES = {
    "wrong_transfer",
    "payment_failed",
    "refund_request",
    "duplicate_payment",
    "merchant_settlement_delay",
    "agent_cash_in_issue",
    "phishing_or_social_engineering",
    "other",
}

VALID_DEPARTMENTS = {
    "customer_support",
    "dispute_resolution",
    "payments_ops",
    "merchant_operations",
    "agent_operations",
    "fraud_risk",
}

VALID_VERDICTS = {"consistent", "inconsistent", "insufficient_data"}

VALID_SEVERITIES = {"low", "medium", "high", "critical"}


# ---------------------------------------------------------------------------
# Request model
# ---------------------------------------------------------------------------


class TransactionEntry(BaseModel):
    transaction_id: str
    timestamp: str
    type: str  # "transfer", "payment", "cash_in", "cash_out", "settlement", "refund"
    amount: float
    counterparty: str
    status: str  # "completed", "failed", "pending", "reversed"


class TicketRequest(BaseModel):
    ticket_id: str
    complaint: str = Field(min_length=1)
    language: Optional[str] = None  # "en", "bn", "mixed"
    channel: Optional[str] = None   # "in_app_chat", "call_center", "email", "merchant_portal", "field_agent"
    user_type: Optional[str] = None # "customer", "merchant", "agent", "unknown"
    campaign_context: Optional[str] = None
    transaction_history: Optional[List[TransactionEntry]] = []
    metadata: Optional[Dict] = None


# ---------------------------------------------------------------------------
# Response model
# ---------------------------------------------------------------------------


class TicketResponse(BaseModel):
    ticket_id: str
    relevant_transaction_id: Optional[str] = None
    evidence_verdict: str  # "consistent" | "inconsistent" | "insufficient_data"
    case_type: str
    severity: str
    department: str
    agent_summary: str
    recommended_next_action: str
    customer_reply: str
    human_review_required: bool
    confidence: Optional[float] = None
    reason_codes: Optional[List[str]] = []

    @field_validator("evidence_verdict")
    @classmethod
    def _validate_verdict(cls, v: str) -> str:
        if v not in VALID_VERDICTS:
            raise ValueError(
                f"evidence_verdict must be one of {sorted(VALID_VERDICTS)}, got {v!r}"
            )
        return v

    @field_validator("case_type")
    @classmethod
    def _validate_case_type(cls, v: str) -> str:
        if v not in VALID_CASE_TYPES:
            raise ValueError(
                f"case_type must be one of {sorted(VALID_CASE_TYPES)}, got {v!r}"
            )
        return v

    @field_validator("severity")
    @classmethod
    def _validate_severity(cls, v: str) -> str:
        if v not in VALID_SEVERITIES:
            raise ValueError(
                f"severity must be one of {sorted(VALID_SEVERITIES)}, got {v!r}"
            )
        return v

    @field_validator("department")
    @classmethod
    def _validate_department(cls, v: str) -> str:
        if v not in VALID_DEPARTMENTS:
            raise ValueError(
                f"department must be one of {sorted(VALID_DEPARTMENTS)}, got {v!r}"
            )
        return v