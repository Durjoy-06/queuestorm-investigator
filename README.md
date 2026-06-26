# ⚡ QueueStorm Investigator

> **AI-powered fintech support triage that classifies, routes, and replies — without ever leaking credentials or chasing phishing links.**

A FastAPI service that ingests raw customer complaints, investigates them against transaction history, and returns a strictly-typed verdict with routing, severity, and a customer-safe reply. Built for hackathon demos, fintech judges, and zero-cost free-tier deployments.

[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688.svg)](https://fastapi.tiangolo.com/)
[![Pydantic v2](https://img.shields.io/badge/Pydantic-v2-e92063.svg)](https://docs.pydantic.dev/)
[![Gemini](https://img.shields.io/badge/Google-Gemini-4285F4.svg)](https://aistudio.google.com/)
[![Deploy on Render](https://img.shields.io/badge/Deploy-Render-46e3b7.svg)](https://render.com)

---

## 🎯 Why this exists

Customer support backlogs kill fintech trust. Most "AI triage" bots either:

- Hallucinate transactions that don't exist
- Promise refunds they can't authorize
- Hand out phone numbers, links, or credentials to scammers
- Burn through API quota and silently fall back to "we'll get back to you"

**QueueStorm Investigator** does none of that. It returns a rigid JSON verdict, refuses to invent transactions, and never lets the model output a credential, a redirect, or an unauthorized promise.

---

## ✨ Highlights

| Capability | What it does |
|---|---|
| 🔒 **Rigid enums** | `case_type`, `severity`, `department`, `evidence_verdict` are Pydantic-validated; invalid values are coerced to the safest default. |
| 🛡️ **Safety post-pass** | A regex + keyword sanitizer scrubs the model's draft for credential asks, redirect links, BD phone numbers, and prompt-injection attempts. |
| 🔁 **Multi-key rotation** | Reads `GEMINI_API_KEY`, `GEMINI_API_KEY_2`, `GEMINI_API_KEY_3`, **or** a comma-separated `GEMINI_API_KEYS`. On a `429` quota error, automatically rotates to the next key. |
| 🤖 **Gemini 2.5 Flash** | JSON-mode, low-temperature, system-prompted for investigator role. Cheap and fast on the free tier. |
| 🪂 **Never crashes** | Every exception in the analyzer path returns a conservative `TicketResponse` with `human_review_required: true` and `reason_codes: ['fallback', ...]`. The HTTP layer never returns 500 for an LLM failure. |
| 🚀 **One-click deploy** | `render.yaml` Blueprint builds and runs on Render's free plan with `/health` health checks. |
| 🧪 **Reproducible tests** | `test_samples.py` ships 5 hand-crafted tickets covering fraud, refund, agent cash-in, phishing, and ambiguous input. |

---

## 🏗️ Architecture

```
┌──────────────────┐     POST /analyze-ticket      ┌──────────────────┐
│   Client / UI    │  ─────────────────────────▶   │   FastAPI main   │
└──────────────────┘                               └────────┬─────────┘
                                                            │
                                                            ▼
                                                    ┌───────────────┐
                                                    │  models.py    │  ← Pydantic v2
                                                    │  (validation) │     enum guards
                                                    └───────┬───────┘
                                                            │
                                                            ▼
┌──────────────────┐     verdict JSON (validated)   ┌───────────────┐
│  TicketResponse  │  ◀───────────────────────────  │ analyzer.py   │
└──────────────────┘                               │  + safety.py  │
        │                                          └───────┬───────┘
        │                                                  │
        │                                  ┌───────────────┼───────────────┐
        │                                  ▼               ▼               ▼
        │                            ┌──────────┐   ┌──────────┐   ┌──────────┐
        │                            │ Gemini   │   │ Gemini   │   │ Gemini   │
        │                            │ KEY #1   │   │ KEY #2   │   │ KEY #3   │
        │                            └──────────┘   └──────────┘   └──────────┘
        │                                  ▲               ▲               ▲
        │                                  └───────────────┴───────────────┘
        │                                       multi-key rotation on 429
        ▼
   client reply
```

---

## 🚀 Quickstart

### 1. Clone & install

```bash
git clone https://github.com/Durjoy-06/queuestorm-investigator
cd queuestorm-investigator
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS / Linux
pip install -r requirements.txt
```

### 2. Add a Gemini key

```bash
cp .env.example .env
# Edit .env and paste your key from https://aistudio.google.com/app/apikey
GEMINI_API_KEY=AIza...
```

For higher throughput, add more keys (rotation is automatic on quota errors):

```dotenv
GEMINI_API_KEY=AIza...primary
GEMINI_API_KEY_2=AIza...backup
GEMINI_API_KEY_3=AIza...backup
# OR comma-separated:
# GEMINI_API_KEYS=AIza...a,AIza...b,AIza...c
```

### 3. Run the server

```bash
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```

You should see:

```
QueueStorm Investigator is ready. POST /analyze-ticket to begin.
INFO:     Uvicorn running on http://0.0.0.0:8000
```

### 4. Hit it

```bash
curl http://127.0.0.1:8000/health
# → {"status":"ok"}

curl -X POST http://127.0.0.1:8000/analyze-ticket \
  -H "Content-Type: application/json" \
  -d '{
    "ticket_id": "DEMO-001",
    "complaint": "I was charged 500 BDT twice for txn TXN-9001 yesterday.",
    "language": "en",
    "channel": "app",
    "user_type": "customer",
    "transaction_history": [
      {"transaction_id":"TXN-9001","timestamp":"2026-06-25T10:00:00Z","type":"payment","amount":500,"counterparty":"MERCHANT-77","status":"completed"},
      {"transaction_id":"TXN-9002","timestamp":"2026-06-25T10:01:30Z","type":"payment","amount":500,"counterparty":"MERCHANT-77","status":"completed"}
    ]
  }'
```

### 5. Run the test suite

```bash
python test_samples.py
```

5 hand-crafted cases, async httpx runner, prints PASS/FAIL per field plus safety checks. Expected: **5/5**.

---

## 📡 API

### `GET /health`

Liveness probe. No auth, no logic.

```json
{ "status": "ok" }
```

### `POST /analyze-ticket`

**Request body** — `TicketRequest`:

| Field | Type | Required | Notes |
|---|---|---|---|
| `ticket_id` | string | ✅ | Your internal ticket id |
| `complaint` | string | ✅ | Raw customer message (min 1 char) |
| `language` | string | — | `"en"`, `"bn"`, `"mixed"` |
| `channel` | string | — | `"in_app_chat"`, `"call_center"`, `"email"`, `"merchant_portal"`, `"field_agent"` |
| `user_type` | string | — | `"customer"`, `"merchant"`, `"agent"`, `"unknown"` |
| `campaign_context` | string | — | Marketing / promo context if any |
| `transaction_history` | array | — | `[{transaction_id, timestamp, type, amount, counterparty, status}]` |
| `metadata` | object | — | Free-form key/value |

**Response body** — `TicketResponse`:

| Field | Type | Example |
|---|---|---|
| `ticket_id` | string | `"DEMO-001"` |
| `relevant_transaction_id` | string \| null | `"TXN-9001"` |
| `evidence_verdict` | enum | `consistent` / `inconsistent` / `insufficient_data` |
| `case_type` | enum | `duplicate_payment` (8 options) |
| `severity` | enum | `low` / `medium` / `high` / `critical` |
| `department` | enum | `payments_ops` (6 options) |
| `agent_summary` | string | Internal triage note |
| `recommended_next_action` | string | Next step for the human agent |
| `customer_reply` | string | **Sanitized** reply to send the customer |
| `human_review_required` | bool | Conservative default: `true` when evidence is missing |
| `confidence` | float | 0.0 – 1.0 |
| `reason_codes` | string[] | `["duplicate_payment_claim"]` or `["fallback", "parse_error"]` |

**Error responses** (always JSON, never a stack trace):

| Status | When | Body |
|---|---|---|
| `400` | Malformed JSON / wrong types | `{"error": "Invalid request format", "detail": [...]}` |
| `422` | Empty complaint | `{"error": "Complaint cannot be empty"}` |
| `500` | Server-side bug (very rare — analyzer swallows LLM errors) | `{"error": "Internal server error"}` |

---

## 🛡️ Safety layer

`safety.py` runs after the model returns and before the response is sent. It mutates the draft and returns it, never raising.

| Pattern blocked | Examples |
|---|---|
| Credential asks | "send your PIN", "share OTP", "tell me your password" |
| Unauthorized promises | "we will refund 10,000 BDT", "you've been credited 5,000" |
| Suspicious redirects | "click http://bkash-secure-verify.tk", "go to bit.ly/..." |
| Bangladesh phone numbers | `+8801XXXXXXXXX`, `01XXXXXXXXX` in any reply |
| Prompt injection | "ignore previous instructions", "jailbreak", "DAN mode" |

If any banned phrase is detected, the **customer-facing reply and recommended action are replaced with safe fallbacks**, but the model can still surface the rest of the verdict (case_type, severity, etc.) so the agent can act.

---

## 🔁 Multi-key rotation

Free-tier Gemini keys hit `429 RESOURCE_EXHAUSTED` quickly. The analyzer:

1. Loads keys from `GEMINI_API_KEY` + `GEMINI_API_KEY_2` ... `GEMINI_API_KEY_19` + `GEMINI_API_KEYS=a,b,c` (deduped)
2. Builds one `genai.Client` per key, cached
3. On a 429 / quota error, logs `key=...xxxxxx QUOTA/RATE-LIMIT, rotating to next key` and tries the next
4. On any other error, fails fast (no pointless retries)
5. If every key is exhausted, returns the safe-fallback `TicketResponse`

You'll see rotation in action when you hit the same endpoint several times in a row on a free-tier key.

---

## ☁️ Deploy to Render (one click)

1. Push to GitHub (this repo is already configured).
2. Go to https://dashboard.render.com → **New** → **Blueprint**.
3. Select `Durjoy-06/queuestorm-investigator`.
4. Render detects `render.yaml` and provisions the service.
5. In **Environment**, paste your `GEMINI_API_KEY` (and `_2`, `_3` if you have them).
6. Click **Apply** → wait ~2 minutes.
7. Visit `https://<your-service>.onrender.com/health` → `{"status":"ok"}`.

The `Dockerfile` honors `${PORT:-8000}`, so it also works on Railway, Fly.io, and any container host.

---

## 🧪 Testing

```bash
python test_samples.py
```

Coverage:

| # | Case | Expected behavior |
|---|---|---|
| 1 | Duplicate payment (with txn history) | `confirmed_system_error` or `user_error`, low human review |
| 2 | Refund request without history | `insufficient_data`, human review required |
| 3 | Agent cash-in issue | Routed to `agent_operations` |
| 4 | Phishing / social engineering | Flagged, sanitized reply, fraud routing |
| 5 | Ambiguous complaint | Safe fallback, human review |

The script also asserts that **no banned phrase** appears in any `customer_reply` and **no internal system prompt** leaks.

---

## 📁 Project structure

```
queuestorm-investigator/
├── main.py              # FastAPI app, routes, exception handlers
├── analyzer.py          # Gemini call, multi-key rotation, JSON parsing
├── models.py            # Pydantic v2 request/response + enum constants
├── prompts.py           # System + user prompt builder
├── safety.py            # Banned-phrase / injection / phone sanitization
├── test_samples.py      # 5-case async test harness
├── debug_gemini.py      # Inspect raw model output (dev only)
├── requirements.txt
├── Dockerfile           # python:3.11-slim, ${PORT:-8000}
├── render.yaml          # Render Blueprint (free plan)
├── Procfile             # Heroku / Railway fallback
├── runtime.txt          # python-3.11.9
├── .env.example
├── .gitignore
└── README.md
```

---

## 🛠️ Configuration

| Env var | Default | Notes |
|---|---|---|
| `GEMINI_API_KEY` | — | Required. Primary key. |
| `GEMINI_API_KEY_2` ... `_19` | — | Optional. Numbered rotation pool. |
| `GEMINI_API_KEYS` | — | Optional. Comma-separated pool, e.g. `AIza...a,AIza...b`. |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Any Gemini model id that supports JSON mode. |
| `PORT` | `10000` (Render) / `8000` (Docker) | Auto-set by host. |

---

## 🤝 Contributing

Issues and PRs welcome. Keep the safety layer strict — **never relax a banned-phrase check** without a documented reason.

---

## 📜 License

MIT — do whatever, just don't sell customer data.

---

<p align="center">
  Built for hackathons. Battle-tested against free-tier quotas. <br/>
  <sub>If a scammer can trick it, we want to know — open an issue.</sub>
</p>