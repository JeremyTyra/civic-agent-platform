"""Session runtime: the single enforcement path every tool call must pass through.

Both the offline simulated agent and the live ElevenLabs webhook call `Runtime.execute_tool`,
so policy, approval, budgets, audit logging and MCP execution behave identically in both modes.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from guardrails import Policy
from minimcp import Server

from .db import Database
from .policy import SENSITIVE_TOOLS, build_policy
from .retrieval import KnowledgeBase
from .safety import redact
from .tools import build_server, call_tool

APPROVAL_MSG = "approval required and not granted"


@dataclass
class Session:
    id: str
    role: str
    policy: Policy
    server: Server
    ctx: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolOutcome:
    tool: str
    status: str  # ok | blocked | pending_approval | error
    data: Any = None
    reason: str = ""
    millis: float = 0.0
    approval_id: int | None = None


def display_args(args: dict) -> dict:
    return {k: ("[NAME]" if k == "last_name" else redact(str(v)) if isinstance(v, str) else v) for k, v in args.items()}


class Runtime:
    def __init__(self, db: Database | None = None, kb: KnowledgeBase | None = None):
        self.db = db or Database()
        self.kb = kb or KnowledgeBase()
        self.sessions: dict[str, Session] = {}

    # --- sessions -------------------------------------------------------------------------
    def create_session(self, role: str = "citizen", mode: str = "simulation", session_id: str | None = None) -> Session:
        sid = session_id or uuid.uuid4().hex[:12]
        if sid in self.sessions:
            return self.sessions[sid]
        self.db.execute("INSERT OR IGNORE INTO sessions VALUES (?,?,?,?)", (sid, role, mode, time.time()))
        session = Session(sid, role, None, build_server(self.db, self.kb, sid))  # type: ignore[arg-type]
        session.policy = build_policy(role, lambda tool, args: self._is_approved(sid, tool, args))
        self.sessions[sid] = session
        self.audit(sid, "session_created", f"role={role} mode={mode}")
        return session

    def audit(self, session_id: str, kind: str, detail: str) -> None:
        self.db.execute("INSERT INTO audit (session_id, kind, detail, created) VALUES (?,?,?,?)",
                        (session_id, kind, redact(detail), time.time()))

    def add_message(self, session_id: str, role: str, content: str, meta: dict | None = None) -> None:
        self.db.execute("INSERT INTO messages (session_id, role, content, meta, created) VALUES (?,?,?,?,?)",
                        (session_id, role, redact(content), json.dumps(meta or {}), time.time()))

    # --- approvals ------------------------------------------------------------------------
    @staticmethod
    def _key(args: dict) -> str:
        return json.dumps(args, sort_keys=True)

    def _is_approved(self, session_id: str, tool: str, args: dict) -> bool:
        return self.db.one("SELECT 1 FROM approvals WHERE session_id=? AND tool=? AND args=? AND status='approved'",
                           (session_id, tool, self._key(args))) is not None

    def _request_approval(self, session_id: str, tool: str, args: dict) -> int:
        existing = self.db.one("SELECT id FROM approvals WHERE session_id=? AND tool=? AND args=? AND status='pending'",
                               (session_id, tool, self._key(args)))
        if existing:
            return existing["id"]
        return self.db.execute("INSERT INTO approvals (session_id, tool, args, status, created) VALUES (?,?,?,?,?)",
                               (session_id, tool, self._key(args), "pending", time.time()))

    def decide_approval(self, approval_id: int, approve: bool, approver_role: str) -> dict:
        """Only staff may decide. On approval the original call is re-run through the full policy path."""
        if approver_role != "staff":
            raise PermissionError("only staff can decide approvals")
        row = self.db.one("SELECT * FROM approvals WHERE id=?", (approval_id,))
        if not row or row["status"] != "pending":
            raise LookupError("no pending approval with that id")
        sid, tool, args = row["session_id"], row["tool"], json.loads(row["args"])
        if not approve:
            self.db.execute("UPDATE approvals SET status='denied', decided=? WHERE id=?", (time.time(), approval_id))
            self.audit(sid, "approval_denied", f"approval={approval_id} tool={tool}")
            self.add_message(sid, "assistant", "A staff member declined that request. I can connect you with a representative.")
            return {"status": "denied"}
        self.db.execute("UPDATE approvals SET status='approved', decided=? WHERE id=?", (time.time(), approval_id))
        self.audit(sid, "approval_granted", f"approval={approval_id} tool={tool}")
        outcome = self.execute_tool(self.sessions[sid], tool, args)
        self.db.execute("UPDATE approvals SET status='executed' WHERE id=?", (approval_id,))
        text = (f"A staff member approved your request and it has been completed: {outcome.data}"
                if outcome.status == "ok" else f"Approved, but the action failed ({outcome.reason}).")
        self.add_message(sid, "assistant", text)
        return {"status": "executed" if outcome.status == "ok" else outcome.status, "outcome": outcome.status}

    # --- the enforcement path -------------------------------------------------------------
    def execute_tool(self, session: Session, tool: str, args: dict) -> ToolOutcome:
        start = time.perf_counter()
        decision = session.policy.check(tool, args)
        if not decision.allowed:
            if tool in SENSITIVE_TOOLS and decision.reason == APPROVAL_MSG:
                aid = self._request_approval(session.id, tool, args)
                outcome = ToolOutcome(tool, "pending_approval", reason=decision.reason, approval_id=aid)
            else:
                outcome = ToolOutcome(tool, "blocked", reason=decision.reason)
        else:
            ok, payload = call_tool(session.server, tool, args)
            outcome = ToolOutcome(tool, "ok" if ok else "error", data=payload if ok else None,
                                  reason="" if ok else str(payload))
        outcome.millis = round((time.perf_counter() - start) * 1000, 2)
        shown = display_args(args)
        self.db.execute("INSERT INTO tool_events (session_id, tool, args, outcome, detail, millis, created) VALUES (?,?,?,?,?,?,?)",
                        (session.id, tool, json.dumps(shown), outcome.status, redact(outcome.reason), outcome.millis, time.time()))
        self.audit(session.id, f"tool_{outcome.status}", f"{tool} {json.dumps(shown)} {outcome.reason}".strip())
        return outcome

    def system_escalation(self, session: Session, reason: str) -> ToolOutcome:
        """Escalation initiated by the runtime itself (e.g. budget exhausted); bypasses the model-facing budget."""
        start = time.perf_counter()
        ok, payload = call_tool(session.server, "escalate_to_human", {"reason": reason})
        outcome = ToolOutcome("escalate_to_human", "ok" if ok else "error", data=payload if ok else None,
                              reason="" if ok else str(payload), millis=round((time.perf_counter() - start) * 1000, 2))
        self.db.execute("INSERT INTO tool_events (session_id, tool, args, outcome, detail, millis, created) VALUES (?,?,?,?,?,?,?)",
                        (session.id, "escalate_to_human", json.dumps({"reason": reason, "initiated_by": "runtime"}),
                         outcome.status, "", outcome.millis, time.time()))
        self.audit(session.id, "forced_escalation", reason)
        return outcome
