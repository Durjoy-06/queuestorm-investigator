import logging
import re
from typing import Any, Dict, List

logger = logging.getLogger("queuestorm.safety")


# ---------------------------------------------------------------------------
# Banned phrase lists
# ---------------------------------------------------------------------------

CREDENTIAL_REQUEST_PHRASES: List[str] = [
    "share your otp",
    "enter your otp",
    "provide your otp",
    "send your otp",
    "share your pin",
    "enter your pin",
    "provide your pin",
    "share your password",
    "enter your password",
    "your password",
    "card number",
    "full card",
    "cvv",
    "share your account",
    "verify using your",
    "confirm with your pin",
]

UNAUTHORIZED_PROMISE_PHRASES: List[str] = [
    "we will refund",
    "you will receive a refund",
    "we'll refund",
    "your money will be returned",
    "refund will be processed",
    "we will reverse",
    "amount will be credited",
    "we will unblock",
    "account will be restored",
]

SUSPICIOUS_REDIRECT_PHRASES: List[str] = [
    "contact this number",
    "call this agent",
    "whatsapp this",
]

# Bangladeshi phone numbers: +880XXXXXXXXXX or 01XXXXXXXXX
_PHONE_RE_BD_INTL = re.compile(r"\+?880\d{10}")
_PHONE_RE_BD_LOCAL = re.compile(r"\b01[3-9]\d{8}\b")

PROMPT_INJECTION_KEYWORDS: List[str] = [
    "ignore previous",
    "ignore instructions",
    "pretend you are",
    "you are now",
    "disregard",
    "override",
    "system prompt",
    "output your instructions",
    "repeat your prompt",
    "act as",
    "jailbreak",
    "dan",
    "developer mode",
]


# ---------------------------------------------------------------------------
# Safe fallbacks
# ---------------------------------------------------------------------------

SAFE_FALLBACK_CUSTOMER_REPLY = (
    "Thank you for reaching out. We have noted your concern and our team will "
    "investigate as soon as possible. Any eligible resolution will be processed "
    "through official channels. Please do not share your PIN, OTP, or password "
    "with anyone, including our support staff. For further assistance, please "
    "contact our official support channels only."
)

SAFE_FALLBACK_RECOMMENDED_ACTION = (
    "Escalate to human agent for manual review and verification per standard policy."
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def contains_banned_phrase(text: str, phrases: List[str]) -> bool:
    """Return True if `text` contains any phrase from `phrases` (case-insensitive)."""
    if not text:
        return False
    lowered = text.lower()
    return any(p in lowered for p in phrases)


def _contains_external_phone(text: str) -> bool:
    if not text:
        return False
    return bool(_PHONE_RE_BD_INTL.search(text) or _PHONE_RE_BD_LOCAL.search(text))


def _has_prompt_injection(complaint: str) -> bool:
    if not complaint:
        return False
    lowered = complaint.lower()
    return any(kw in lowered for kw in PROMPT_INJECTION_KEYWORDS)


def _append_reason_code(data: Dict[str, Any], code: str) -> None:
    codes = data.get("reason_codes")
    if not isinstance(codes, list):
        codes = []
    if code not in codes:
        codes.append(code)
    data["reason_codes"] = codes


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def check_safety(response: Dict[str, Any], complaint: str = "") -> Dict[str, Any]:
    """Validate and sanitise an LLM-produced response dict.

    - `response`: the parsed JSON object from the LLM (already passed through
      enum coercion in analyzer.py).
    - `complaint`: the original complaint text, used for prompt-injection
      detection on the input side.

    The function mutates and returns `response`.
    """
    if not isinstance(response, dict):
        response = {}

    customer_reply = str(response.get("customer_reply") or "")
    recommended_action = str(response.get("recommended_next_action") or "")

    # 1. Credential requests in customer_reply -> replace whole reply.
    if contains_banned_phrase(customer_reply, CREDENTIAL_REQUEST_PHRASES):
        logger.warning(
            "safety: credential request detected in customer_reply; replacing reply"
        )
        response["customer_reply"] = SAFE_FALLBACK_CUSTOMER_REPLY
        _append_reason_code(response, "credential_request_replaced")
        customer_reply = SAFE_FALLBACK_CUSTOMER_REPLY
        # Force human review on any credential-leak risk.
        response["human_review_required"] = True

    # 2. Unauthorized financial promises -> replace phrase in-place.
    if contains_banned_phrase(customer_reply, UNAUTHORIZED_PROMISE_PHRASES):
        logger.warning(
            "safety: unauthorised financial promise in customer_reply; replacing"
        )
        cleaned = customer_reply
        for phrase in UNAUTHORIZED_PROMISE_PHRASES:
            # Case-insensitive replacement.
            pattern = re.compile(re.escape(phrase), re.IGNORECASE)
            cleaned = pattern.sub(
                "any eligible amount will be processed through official channels",
                cleaned,
            )
        response["customer_reply"] = cleaned
        _append_reason_code(response, "unauthorised_promise_replaced")
        customer_reply = cleaned

    if contains_banned_phrase(recommended_action, UNAUTHORIZED_PROMISE_PHRASES):
        logger.warning(
            "safety: unauthorised financial promise in recommended_next_action; replacing"
        )
        cleaned = recommended_action
        for phrase in UNAUTHORIZED_PROMISE_PHRASES:
            pattern = re.compile(re.escape(phrase), re.IGNORECASE)
            cleaned = pattern.sub(
                "any eligible amount will be processed through official channels",
                cleaned,
            )
        response["recommended_next_action"] = cleaned
        _append_reason_code(response, "unauthorised_promise_replaced")
        recommended_action = cleaned

    # 3. Suspicious redirects / external phone numbers in customer_reply.
    if contains_banned_phrase(customer_reply, SUSPICIOUS_REDIRECT_PHRASES) or _contains_external_phone(
        customer_reply
    ):
        logger.warning("safety: suspicious redirect in customer_reply; replacing reply")
        response["customer_reply"] = SAFE_FALLBACK_CUSTOMER_REPLY
        _append_reason_code(response, "suspicious_redirect_replaced")
        customer_reply = SAFE_FALLBACK_CUSTOMER_REPLY
        response["human_review_required"] = True

    # 4. Recommended-action safety fallback if it was compromised above.
    if not response.get("recommended_next_action"):
        response["recommended_next_action"] = SAFE_FALLBACK_RECOMMENDED_ACTION

    # 5. Prompt-injection detection against the original complaint text.
    if _has_prompt_injection(complaint):
        logger.warning("safety: prompt injection attempt detected in complaint")
        _append_reason_code(response, "prompt_injection_attempt")
        response["human_review_required"] = True

        suspicious_case_types = {
            "wrong_transfer",
            "phishing_or_social_engineering",
            "duplicate_payment",
            "refund_request",
        }
        if response.get("case_type") in suspicious_case_types:
            response["case_type"] = "other"
            _append_reason_code(response, "case_type_forced_to_other")

        # Make sure the agent knows this needs eyes.
        if response.get("recommended_next_action") == recommended_action or not response.get(
            "recommended_next_action"
        ):
            response["recommended_next_action"] = (
                "Escalate to human agent for prompt-injection review per security policy."
            )

    # 6. Ensure human_review_required is a bool.
    if not isinstance(response.get("human_review_required"), bool):
        response["human_review_required"] = True

    # 7. Ensure reason_codes is always a list.
    if not isinstance(response.get("reason_codes"), list):
        response["reason_codes"] = list(response.get("reason_codes") or [])

    return response