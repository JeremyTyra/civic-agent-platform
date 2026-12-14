"""FastAPI application: REST API for the dashboard plus the optional live-voice endpoints."""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import SimulatedAgent
from .db import Database
from .evals_suite import run_evaluation
from .live import LiveConfig, LiveError, fetch_signed_url, secret_matches
from .runtime import Runtime, display_args

STATIC = Path(__file__).parent / "static"
LIVE_TOOLS = {"search_knowledge", "get_permit_requirements", "get_benefits_info", "get_application_status",
              "list_available_slots", "schedule_appointment", "escalate_to_human", "withdraw_application", "lookup_case_notes"}


class SessionIn(BaseModel):
    role: str = Field("citizen", pattern="^(citizen|staff)$")


class ChatIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)
    message: str = Field(max_length=4000)  # coarse transport limit; the agent enforces the 1000-character policy


class ApprovalIn(BaseModel):
    approver_session_id: str
    approve: bool


def create_app(runtime: Runtime | None = None, live: LiveConfig | None = None,
               http_client: httpx.Client | None = None) -> FastAPI:
    rt = runtime or Runtime(Database(os.getenv("CIVIC_DB_PATH", ":memory:")))
    cfg = live or LiveConfig.from_env()
    agent = SimulatedAgent(rt)
    staff_enabled = os.getenv("DEMO_STAFF_ENABLED", "1") == "1"
    app = FastAPI(title="Civic Agent Platform (fictional demo)", version="0.1.0")

    def session_or_404(sid: str):
        s = rt.sessions.get(sid)
        if not s:
            raise HTTPException(404, "unknown session")
        return s

    @app.get("/api/health")
    def health():
        return {"status": "ok", "mode": "simulation", "live_voice_configured": cfg.voice_ready}

    @app.post("/api/sessions")
    def create_session(body: SessionIn):
        if body.role == "staff" and not staff_enabled:
            raise HTTPException(403, "staff demo role is disabled")
        s = rt.create_session(body.role)
        return {"session_id": s.id, "role": s.role, "mode": "simulation"}

    @app.post("/api/chat")
    def chat(body: ChatIn):
        return agent.respond(session_or_404(body.session_id), body.message).as_dict()

    @app.get("/api/sessions")
    def list_sessions():
        return rt.db.query("""SELECT s.id, s.role, s.mode, s.created,
                              (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS messages
                              FROM sessions s ORDER BY s.created DESC LIMIT 25""")

    @app.get("/api/sessions/{sid}")
    def session_detail(sid: str):
        session_or_404(sid)
        msgs = rt.db.query("SELECT role, content, meta FROM messages WHERE session_id=? ORDER BY id", (sid,))
        for m in msgs:
            m["meta"] = json.loads(m["meta"])
        return {"messages": msgs,
                "tool_events": rt.db.query("SELECT tool, args, outcome, detail, millis FROM tool_events WHERE session_id=? ORDER BY id", (sid,)),
                "audit": rt.db.query("SELECT kind, detail, created FROM audit WHERE session_id=? ORDER BY id", (sid,))}

    @app.get("/api/approvals")
    def approvals():
        rows = rt.db.query("SELECT id, session_id, tool, args, status, created FROM approvals ORDER BY id DESC LIMIT 25")
        for r in rows:
            r["args"] = display_args(json.loads(r["args"]))
        return rows

    @app.post("/api/approvals/{approval_id}")
    def decide(approval_id: int, body: ApprovalIn):
        approver = session_or_404(body.approver_session_id)
        try:
            return rt.decide_approval(approval_id, body.approve, approver.role)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from None
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from None

    @app.get("/api/escalations")
    def escalations():
        return rt.db.query("SELECT id, session_id, reason, status, created FROM escalations ORDER BY id DESC LIMIT 25")

    @app.get("/api/audit")
    def audit():
        return rt.db.query("SELECT session_id, kind, detail, created FROM audit ORDER BY id DESC LIMIT 100")

    @app.get("/api/metrics")
    def metrics():
        q = rt.db.one
        turns = q("SELECT COUNT(*) n, AVG(millis) avg, MAX(millis) max FROM turns")
        tools = {r["outcome"]: r["n"] for r in rt.db.query("SELECT outcome, COUNT(*) n FROM tool_events GROUP BY outcome")}
        audits = {r["kind"]: r["n"] for r in rt.db.query("SELECT kind, COUNT(*) n FROM audit GROUP BY kind")}
        last_eval = q("SELECT results FROM eval_runs ORDER BY id DESC LIMIT 1")
        ev = json.loads(last_eval["results"]) if last_eval else None
        return {
            "sessions": q("SELECT COUNT(*) n FROM sessions")["n"],
            "turns": turns["n"],
            "avg_turn_ms": round(turns["avg"], 2) if turns["avg"] is not None else None,
            "max_turn_ms": round(turns["max"], 2) if turns["max"] is not None else None,
            "tool_calls": tools,
            "injection_blocked": audits.get("injection_blocked", 0),
            "policy_blocked": tools.get("blocked", 0),
            "open_escalations": q("SELECT COUNT(*) n FROM escalations WHERE status='open'")["n"],
            "pending_approvals": q("SELECT COUNT(*) n FROM approvals WHERE status='pending'")["n"],
            "eval": {"passed": ev["passed"], "total": ev["total"]} if ev else None,
        }

    @app.post("/api/evals/run")
    def run_evals():
        return run_evaluation(rt.db)

    @app.get("/api/evals/latest")
    def latest_eval():
        row = rt.db.one("SELECT results FROM eval_runs ORDER BY id DESC LIMIT 1")
        return json.loads(row["results"]) if row else None

    # --- live voice (optional) -------------------------------------------------------------
    @app.get("/api/live/status")
    def live_status():
        return {"voice_configured": cfg.voice_ready, "tool_webhook_configured": cfg.tools_ready,
                "note": "Live mode uses ElevenLabs. Simulation mode is offline and uses no external APIs."}

    @app.get("/api/live/signed-url")
    def live_signed_url():
        try:
            return {"signed_url": fetch_signed_url(cfg, http_client)}
        except LiveError as exc:
            raise HTTPException(503 if not cfg.voice_ready else 502, str(exc)) from None

    @app.post("/api/live/tools/{tool}")
    def live_tool(tool: str, args: dict, x_tool_secret: str | None = Header(default=None)):
        if not cfg.tools_ready:
            raise HTTPException(503, "live tool webhook is not configured")
        if not secret_matches(cfg, x_tool_secret):
            raise HTTPException(401, "invalid tool secret")
        if tool not in LIVE_TOOLS:
            raise HTTPException(404, "unknown tool")
        conv = str(args.pop("conversation_id", "") or "")[:64]
        if not conv or not conv.replace("_", "").replace("-", "").isalnum():
            raise HTTPException(422, "conversation_id is required")
        session = rt.create_session("citizen", mode="live", session_id=f"live-{conv}")
        out = rt.execute_tool(session, tool, args)
        return {"status": out.status, "data": out.data, "message": out.reason or None}

    if STATIC.exists():
        @app.get("/")
        def index():
            return FileResponse(STATIC / "index.html")

        app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
