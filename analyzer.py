import json
import logging
import os
import re
from typing import Any, Dict, List

from dotenv import load_dotenv

from models import (
    TicketRequest,
    TicketResponse,
    VALID_CASE_TYPES,
    VALID_DEPARTMENTS,
    VALID_SEVERITIES,
    VALID_VERDICTS,
)
from prompts import build_system_prompt, build_user_prompt
from safety import check_safety

# Load environment variables from a .env file (if present). Loaded once at import.
load_dotenv()

logger = logging.getLogger("queuestorm.analyzer")

# Gemini model + generation limits. Switch the model id here if you want a
# different Gemini variant (e.g. "gemini-2.5-pro").
# Note: free-tier quota for `gemini-2.0-flash` is often 0; pick a model that
# still has free quota for your project, e.g. "gemini-2.5-flash" or
# "gemini-2.0-flash-exp".
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_MAX_OUTPUT_TOKENS = 1000

# Lazily-initialised Gemini client cache, keyed by API key, so tests / local
# runs without an API key can still import this module.
_clients: Dict[str, Any] = {}
# Per-key round-robin cursor for load distribution.
_round_robin_index: int = 0


def _load_keys() -> List[str]:
    """Load Gemini API keys from the environment.

    Supports three shapes (merged in this order, dedup'd):
      - GEMINI_API_KEYS=key1,key2,key3      (comma-separated rotation pool)
      - GEMINI_API_KEY=key1                 (single primary key)
      - GEMINI_API_KEY_2, _3, _4, ...       (numbered suffix keys)
    """
    keys: List[str] = []

    pool_raw = os.environ.get("GEMINI_API_KEYS")
    if pool_raw:
        for piece in pool_raw.split(","):
            k = piece.strip()
            if k:
                keys.append(k)

    single = os.environ.get("GEMINI_API_KEY")
    if single and single.strip():
        keys.append(single.strip())

    # Numbered suffixes — keep adding until the env var is missing.
    for n in range(2, 20):
        v = os.environ.get(f"GEMINI_API_KEY_{n}")
        if v and v.strip():
            keys.append(v.strip())

    # De-duplicate while preserving order.
    seen = set()
    deduped: List[str] = []
    for k in keys:
        if k not in seen:
            seen.add(k)
            deduped.append(k)
    return deduped


def _get_client(api_key: str) -> Any:
    """Return a cached Gemini client for the given API key."""
    if api_key in _clients:
        return _clients[api_key]
    from google import genai  # type: ignore[import-not-found]
    client = genai.Client(api_key=api_key)
    _clients[api_key] = client
    return client


def _next_key(keys: List[str]) -> str:
    """Round-robin pick of the next API key."""
    global _round_robin_index
    if not keys:
        raise RuntimeError("No Gemini API keys configured (set GEMINI_API_KEY or GEMINI_API_KEYS)")
    key = keys[_round_robin_index % len(keys)]
    _round_robin_index += 1
    return key


def _is_quota_error(exc: Exception) -> bool:
    """Return True if `exc` looks like a rate-limit / quota-exhausted error."""
    name = type(exc).__name__
    if name in {"ClientError", "ServerError"}:
        # google-genai raises ClientError(429, ...) for RESOURCE_EXHAUSTED.
        status = getattr(exc, "code", None) or getattr(exc, "status_code", None)
        if status == 429:
            return True
        msg = str(exc).lower()
        return "resource_exhausted" in msg or "quota" in msg or "rate" in msg
    msg = str(exc).lower()
    return "resource_exhausted" in msg or "quota exceeded" in msg


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


def _strip_code_fences(text: str) -> str:
    """Remove ```json ... ``` wrappers if the model adds them anyway."""
    match = _CODE_FENCE_RE.search(text)
    if match:
        return match.group(1).strip()
    return text.strip()


def _safe_fallback(ticket_id: str) -> Dict[str, Any]:
    """Conservative response used when the LLM fails or returns invalid JSON."""
    return {
        "ticket_id": ticket_id,
        "relevant_transaction_id": None,
        "evidence_verdict": "insufficient_data",
        "case_type": "other",
        "severity": "medium",
        "department": "customer_support",
        "agent_summary": "Unable to analyze ticket automatically. Manual review required.",
        "recommended_next_action": "Assign to human agent for manual review.",
        "customer_reply": (
            "Thank you for contacting us. We have received your concern and our "
            "team will review it shortly. For further assistance, please contact "
            "our official support channels only."
        ),
        "human_review_required": True,
        "confidence": 0.0,
        "reason_codes": ["fallback", "parse_error"],
    }


def _coerce_enums(data: Dict[str, Any]) -> Dict[str, Any]:
    """Coerce any invalid enum value to its safest default."""
    if data.get("evidence_verdict") not in VALID_VERDICTS:
        data["evidence_verdict"] = "insufficient_data"
    if data.get("case_type") not in VALID_CASE_TYPES:
        data["case_type"] = "other"
    if data.get("department") not in VALID_DEPARTMENTS:
        data["department"] = "customer_support"
    if data.get("severity") not in VALID_SEVERITIES:
        data["severity"] = "medium"
    return data


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


async def analyze_ticket(ticket: TicketRequest) -> TicketResponse:
    """Analyse a ticket via the Google Gemini API and return a validated response.

    Never raises: any failure mode returns the safe fallback TicketResponse.
    """
    fallback = _safe_fallback(ticket.ticket_id)

    try:
        system_prompt = build_system_prompt()
        user_prompt = build_user_prompt(ticket)

        keys = _load_keys()
        if not keys:
            raise RuntimeError(
                "No Gemini API keys configured (set GEMINI_API_KEY or GEMINI_API_KEYS)"
            )

        # google-genai is sync at the SDK level; run it in a thread so we keep
        # the FastAPI event loop unblocked.
        import asyncio

        from google.genai import types  # type: ignore[import-not-found]

        raw_text: str = ""
        last_error: Exception | None = None

        # Try every key in the pool until one succeeds. On a quota / rate-limit
        # error we move to the next key; any other error stops immediately.
        for key in keys:
            client = _get_client(key)

            def _call() -> Any:
                return client.models.generate_content(
                    model=GEMINI_MODEL,
                    contents=user_prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        max_output_tokens=GEMINI_MAX_OUTPUT_TOKENS,
                        # JSON-only response; works well with Flash models.
                        response_mime_type="application/json",
                        temperature=0.2,
                    ),
                )

            try:
                response = await asyncio.to_thread(_call)
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if _is_quota_error(exc):
                    print(
                        f"[analyze-ticket] key=...{key[-6:]} "
                        f"QUOTA/RATE-LIMIT, rotating to next key "
                        f"err={type(exc).__name__}: {exc}"
                    )
                    continue
                # Non-quota error: surface immediately, no fallback to next key.
                raise

            raw_text = getattr(response, "text", None) or ""
            if not raw_text and getattr(response, "candidates", None):
                # Fallback: stitch together any text parts.
                parts: list[str] = []
                for cand in response.candidates:
                    content = getattr(cand, "content", None)
                    if not content:
                        continue
                    for part in getattr(content, "parts", []) or []:
                        text = getattr(part, "text", None)
                        if text:
                            parts.append(text)
                raw_text = "".join(parts)

            if raw_text:
                # Successful response; skip remaining keys.
                break

            # Empty response — treat as transient and try the next key.
            last_error = RuntimeError("Gemini returned empty response")
            print(
                f"[analyze-ticket] key=...{key[-6:]} EMPTY response, "
                f"trying next key"
            )

        if not raw_text:
            # All keys exhausted.
            raise RuntimeError(
                f"All {len(keys)} Gemini key(s) returned no usable response "
                f"(last error: {type(last_error).__name__ if last_error else 'None'}: "
                f"{last_error})"
            )

        cleaned = _strip_code_fences(raw_text)

        try:
            parsed: Dict[str, Any] = json.loads(cleaned)
        except (ValueError, TypeError) as exc:
            logger.warning(
                "analyze_ticket: JSON parse failed for ticket %s: %s",
                ticket.ticket_id,
                exc,
            )
            return TicketResponse(**fallback)

        if not isinstance(parsed, dict):
            logger.warning(
                "analyze_ticket: LLM returned non-object JSON for ticket %s",
                ticket.ticket_id,
            )
            return TicketResponse(**fallback)

        # Always trust the inbound ticket_id, never the model.
        parsed["ticket_id"] = ticket.ticket_id

        # Coerce any invalid enum to its safest default.
        parsed = _coerce_enums(parsed)

        # Safety post-pass on the model's draft before constructing the model.
        # Forward the complaint so the prompt-injection branch can run.
        parsed = check_safety(parsed, complaint=ticket.complaint)

        return TicketResponse(**parsed)

    except Exception as exc:  # noqa: BLE001 - never propagate to FastAPI
        # Surface the real cause server-side. The API still returns the safe
        # fallback to the client.
        logger.exception(
            "analyze_ticket: unexpected failure for ticket %s",
            ticket.ticket_id,
        )
        print(
            f"[analyze-ticket] FAILED ticket={ticket.ticket_id} "
            f"error={type(exc).__name__}: {exc}"
        )
        return TicketResponse(**fallback)