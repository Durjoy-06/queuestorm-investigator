import sys
import time

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from analyzer import analyze_ticket
from models import TicketRequest, TicketResponse

# Load environment variables from .env (if present) at startup.
load_dotenv()

# Force unbuffered stdout/stderr so Docker logs stream properly.
sys.stdout.reconfigure(line_buffering=True)
sys.stderr.reconfigure(line_buffering=True)

app = FastAPI(title="QueueStorm Investigator")

# Friendly landing page so root URL never returns {"detail":"Not Found"}.
@app.get("/")
def read_root():
    return {
        "service": "QueueStorm Investigator",
        "status": "running",
        "docs": "/docs",
        "health": "/health",
        "endpoint": "POST /analyze-ticket",
    }

# CORS: open for the judge harness and local dev. Tighten in real production.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def _startup_banner() -> None:
    print("QueueStorm Investigator is ready. POST /analyze-ticket to begin.")


@app.get("/health")
async def health() -> dict:
    """Liveness probe. No auth, no logic, instant response."""
    return {"status": "ok"}


@app.post("/analyze-ticket", response_model=TicketResponse)
async def analyze_ticket_endpoint(request: TicketRequest) -> JSONResponse:
    """Analyze a support ticket. Never raises to FastAPI — everything is caught here."""
    start = time.perf_counter()

    try:
        # Explicit guard: empty complaint is a client error, not a 500.
        complaint = (request.complaint or "").strip()
        if not complaint:
            print(f"[analyze-ticket] {request.ticket_id} rejected: empty complaint")
            return JSONResponse(
                status_code=422,
                content={"error": "Complaint cannot be empty"},
            )

        # Sanitize the complaint on the model so downstream sees the trimmed form.
        request.complaint = complaint

        response: TicketResponse = await analyze_ticket(request)

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        print(
            f"[analyze-ticket] ticket_id={response.ticket_id} "
            f"case_type={response.case_type} severity={response.severity} "
            f"department={response.department} "
            f"human_review={response.human_review_required} "
            f"elapsed_ms={elapsed_ms:.1f}"
        )
        return JSONResponse(status_code=200, content=response.model_dump())

    except RequestValidationError as exc:
        # Defensive: FastAPI usually intercepts these before the route runs,
        # but we keep this branch in case schema is relaxed in the future.
        print(f"[analyze-ticket] validation error: {exc}")
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid request format", "detail": str(exc.errors())},
        )

    except Exception as exc:  # noqa: BLE001 - never let the service crash
        # Log server-side only. Never expose traceback, message details, or env to the client.
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        print(
            f"[analyze-ticket] unhandled exception after {elapsed_ms:.1f}ms: "
            f"{type(exc).__name__}"
        )
        return JSONResponse(
            status_code=500,
            content={"error": "Internal server error"},
        )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI-level validation handler (e.g., malformed JSON or wrong types)."""
    return JSONResponse(
        status_code=400,
        content={"error": "Invalid request format", "detail": str(exc.errors())},
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Last-resort safety net: log server-side, return generic 500."""
    print(
        f"[global] unhandled exception on {request.method} {request.url.path}: "
        f"{type(exc).__name__}"
    )
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error"},
    )
