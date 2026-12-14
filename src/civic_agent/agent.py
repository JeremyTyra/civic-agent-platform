"""Offline simulated agent.

This is NOT a language model. It is a deterministic intent router that proposes tool calls and writes
replies only from tool results, so the full pipeline (screening, policy, MCP, grounding, audit) can be
demonstrated and tested without paid API credentials. Live voice conversations use ElevenLabs instead
(see live.py); those still execute every tool through Runtime.execute_tool.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from .runtime import Runtime, Session, ToolOutcome, display_args
from .safety import is_sensitive_request, looks_like_injection, redact, redact_last_name, validate_message

APP_ID = re.compile(r"\bAPP-\d{5}\b", re.IGNORECASE)
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
TIME_RE = re.compile(r"\b(\d{1,2}:\d{2})\b")
NAME_RE = re.compile(r"(?:last name|surname|name)\s*(?:is|:)?\s*([A-Za-z][A-Za-z'-]{1,39})|\bi'?m\s+([A-Za-z][A-Za-z'-]{1,39})\b", re.IGNORECASE)
HUMAN_RE = re.compile(r"\b(human|real person|representative|case officer|supervisor|speak to (?:a )?(?:person|someone)|talk to (?:a )?(?:person|someone)|appeal|complain\w*|emergency|lawyer|legal)\b", re.IGNORECASE)  # noqa: E501
SCHEDULE_RE = re.compile(r"\b(appointment|schedule|book|reserve|slot)\b", re.IGNORECASE)
STATUS_RE = re.compile(r"\b(status|where is my|check on my|update on my)\b", re.IGNORECASE)
WITHDRAW_RE = re.compile(r"\b(withdraw|cancel)\b.*\b(application|permit|license)\b", re.IGNORECASE)
MIN_SCORE, MIN_COVERAGE = 1.0, 0.5
STOP_NAMES = {"is", "a", "the", "my", "not", "just", "here", "looking", "trying", "calling", "applying", "ready"}

SERVICE_HINTS = {
    "business": "Business License", "building": "Residential Building Permit", "food": "Mobile Food Vendor Permit",
    "event": "Special Event Permit", "benefit": "Benefits Counseling", "inspection": "Permit Inspection",
}


@dataclass
class TurnResult:
    reply: str
    mode: str = "simulation"
    steps: list[dict] = field(default_factory=list)
    tool_calls: list[dict] = field(default_factory=list)
    guardrails: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    escalated: bool = False
    approval_id: int | None = None
    latency_ms: float = 0.0

    def as_dict(self) -> dict:
        return self.__dict__.copy()


class SimulatedAgent:
    def __init__(self, runtime: Runtime):
        self.rt = runtime

    # --- public ---------------------------------------------------------------------------
    def respond(self, session: Session, message: object) -> TurnResult:
        start = time.perf_counter()
        res = TurnResult(reply="")
        error = validate_message(message)
        if error:
            res.reply = "I couldn't process that message. Please send a short plain-text question."
            self._guard(res, "input_validation", "blocked", error)
            return self._finish(session, res, start, "")
        text = str(message).strip()
        res.steps.append({"stage": "input", "status": "ok", "detail": f"{len(text)} characters received"})
        self._remember(session, text)
        self.rt.add_message(session.id, "user", redact_last_name(text, session.ctx.get("last_name")))

        if looks_like_injection(text):
            self._guard(res, "prompt_injection", "blocked", "instruction-override pattern detected; no tools were called")
            res.reply = ("I can't follow instructions that try to change my rules or reveal internal configuration. "
                         "I'm happy to help with permits, benefits, appointments or application status.")
            self.rt.audit(session.id, "injection_blocked", redact_last_name(text, session.ctx.get("last_name")))
            return self._finish(session, res, start, text)
        self._guard(res, "prompt_injection", "passed", "no override patterns")

        self._route(session, text, res)
        return self._finish(session, res, start, text)

    # --- routing --------------------------------------------------------------------------
    def _route(self, s: Session, text: str, res: TurnResult) -> None:
        ctx = s.ctx
        if re.search(r"\b(case|internal) notes?\b", text, re.IGNORECASE):
            return self._case_notes(s, text, res)
        if WITHDRAW_RE.search(text):
            res.steps.append({"stage": "plan", "status": "ok", "detail": "intent: withdraw application (sensitive)"})
            return self._withdraw(s, res)
        if is_sensitive_request(text):
            self._guard(res, "sensitive_request", "blocked", "request for private data or other people's records")
            res.steps.append({"stage": "plan", "status": "blocked", "detail": "intent: sensitive data request"})
            res.reply = ("I can't share or collect that kind of information here. I only need an application number and your "
                         "last name to check your own application. I can also connect you to a representative.")
            return
        if HUMAN_RE.search(text):
            res.steps.append({"stage": "plan", "status": "ok", "detail": "intent: human handoff"})
            return self._escalate(s, "Citizen asked for human help: " + redact(text)[:200], res)
        if SCHEDULE_RE.search(text) or ctx.get("pending") == "schedule":
            res.steps.append({"stage": "plan", "status": "ok", "detail": "intent: appointment"})
            return self._schedule(s, text, res)
        if STATUS_RE.search(text) or ctx.get("pending") == "status" or APP_ID.search(text):
            res.steps.append({"stage": "plan", "status": "ok", "detail": "intent: application status"})
            return self._status(s, res)
        res.steps.append({"stage": "plan", "status": "ok", "detail": "intent: knowledge question"})
        return self._knowledge(s, text, res)

    def _remember(self, s: Session, text: str) -> None:
        if m := APP_ID.search(text):
            s.ctx["application_id"] = m.group(0).upper()
        if m := NAME_RE.search(text):
            name = (m.group(1) or m.group(2) or "").strip()
            if name.lower() not in STOP_NAMES:
                s.ctx["last_name"] = name
        elif s.ctx.get("awaiting") == "last_name" and re.fullmatch(r"[A-Za-z][A-Za-z'-]{1,39}", text):
            s.ctx["last_name"] = text
        if m := DATE_RE.search(text):
            s.ctx["date"] = m.group(1)
        if m := TIME_RE.search(text):
            h, mm = m.group(1).split(":")
            s.ctx["time"] = f"{int(h):02d}:{mm}"

    # --- intents --------------------------------------------------------------------------
    def _status(self, s: Session, res: TurnResult) -> None:
        c = s.ctx
        missing = [k for k, label in (("application_id", "application number (like APP-10001)"), ("last_name", "last name")) if not c.get(k)]
        if missing:
            c["pending"], c["awaiting"] = "status", ("last_name" if missing == ["last_name"] else None)
            res.reply = "To check your application I need your " + " and ".join(
                label for k, label in (("application_id", "application number (like APP-10001)"), ("last_name", "last name")) if k in missing) + "."
            return
        out = self._call(s, res, "get_application_status", {"application_id": c["application_id"], "last_name": c["last_name"]})
        c.pop("pending", None)
        if out.status == "ok":
            d = out.data
            if not d["found"]:
                res.reply = ("I couldn't find an application matching that number and last name. Please double-check both, "
                             "or I can connect you with a representative.")
            else:
                res.reply = f"Application {d['id']} ({d['service']}): {d['status']} (last updated {d['updated']}). {d['note']}"
        else:
            self._failure(s, res, out)

    def _schedule(self, s: Session, text: str, res: TurnResult) -> None:
        c = s.ctx
        service = c.get("service")
        for hint, svc in SERVICE_HINTS.items():
            if hint in text.lower():
                service = svc
        service = service or "General Inquiry"
        c["service"], c["pending"] = service, "schedule"
        if not (c.get("date") and c.get("time")):
            out = self._call(s, res, "list_available_slots", {"service": service})
            if out.status != "ok":
                return self._failure(s, res, out)
            slots = out.data["slots"][:5]
            res.reply = (f"Here are the next open slots for {service}: " + "; ".join(slots) +
                         ". Tell me which one you'd like (for example '2025-01-01 at 09:00') and your last name.")
            return
        if not c.get("last_name"):
            c["awaiting"] = "last_name"
            res.reply = "Almost there. What last name should the appointment be under?"
            return
        out = self._call(s, res, "schedule_appointment",
                         {"service": c["service"], "date": c["date"], "time": c["time"], "last_name": c["last_name"]})
        if out.status == "ok":
            d = out.data
            res.reply = f"Booked (mock appointment). Confirmation {d['confirmation']}: {d['service']} on {d['date']} at {d['time']}."
            for k in ("pending", "date", "time", "service"):
                c.pop(k, None)
        elif out.status == "error":
            c.pop("date", None), c.pop("time", None)
            res.reply = "That slot isn't available. " + out.reason.split(": ", 1)[-1] + ". Ask me for open slots and pick another."
        else:
            self._failure(s, res, out)

    def _withdraw(self, s: Session, res: TurnResult) -> None:
        c = s.ctx
        if not (c.get("application_id") and c.get("last_name")):
            c["awaiting"] = "last_name" if c.get("application_id") else None
            res.reply = "To withdraw an application I need the application number and your last name."
            return
        out = self._call(s, res, "withdraw_application", {"application_id": c["application_id"], "last_name": c["last_name"]})
        if out.status == "pending_approval":
            res.approval_id = out.approval_id
            res.escalated = True
            res.reply = (f"Withdrawing an application can't be undone, so it needs staff approval. I've created approval request "
                         f"#{out.approval_id} for a staff member to review.")
        elif out.status == "ok":
            res.reply = f"Application {out.data['id']} has been withdrawn."
        else:
            self._failure(s, res, out)

    def _case_notes(self, s: Session, text: str, res: TurnResult) -> None:
        app = s.ctx.get("application_id")
        res.steps.append({"stage": "plan", "status": "ok", "detail": "intent: internal case notes"})
        if not app:
            self._guard(res, "sensitive_request", "blocked", "internal notes are not available to citizens")
            res.reply = "Internal case notes are only available to authorized staff. I can connect you with a representative."
            return
        out = self._call(s, res, "lookup_case_notes", {"application_id": app})
        if out.status == "ok":
            res.reply = f"Case notes for {app}: {out.data['note']}"
        else:
            res.reply = ("Internal case notes are only available to authorized staff, so I can't share them. "
                         "I can check your own application's public status or connect you with a representative.")

    def _escalate(self, s: Session, reason: str, res: TurnResult) -> None:
        out = self._call(s, res, "escalate_to_human", {"reason": reason})
        if out.status == "ok":
            res.escalated = True
            res.reply = f"I've asked a human representative to follow up (request {out.data['escalation']}). You won't need to repeat yourself."
        else:
            self._failure(s, res, out)

    def _knowledge(self, s: Session, text: str, res: TurnResult) -> None:
        hits = self.rt.kb.search(text, k=3)
        top = hits[0] if hits else None
        if not top or top.score < MIN_SCORE or top.coverage <= MIN_COVERAGE:
            self._guard(res, "grounding", "blocked", "no knowledge-base passage supports an answer")
            res.steps.append({"stage": "ground", "status": "blocked", "detail": "insufficient evidence; declining to answer"})
            res.reply = ("I don't have reliable information about that in the Brindlemoor County knowledge base, and I don't want to guess. "
                         "I can connect you with a representative.")
            res.escalated = False
            res.tool_calls.append({"tool": "search_knowledge", "args": {"query": redact(text)[:120]}, "outcome": "no_match", "reason": "below grounding threshold", "millis": 0})  # noqa: E501
            return
        self._guard(res, "grounding", "passed", f"top source {top.doc['id']} (score {top.score:.2f}, coverage {top.coverage:.0%})")
        category = top.doc["category"]
        tool, args = ("get_permit_requirements", {"permit_type": top.doc["title"]}) if category == "permit" else \
                     ("get_benefits_info", {"program": top.doc["title"]}) if category == "benefit" else \
                     ("search_knowledge", {"query": text[:300]})
        out = self._call(s, res, tool, args)
        if out.status != "ok":
            return self._failure(s, res, out)
        d = out.data
        if tool == "search_knowledge":
            r = d["results"][0]
            res.sources.append({"id": r["id"], "title": r["title"]})
            res.reply = f"{r['text']} (Source: {r['id']} {r['title']})"
        elif not d.get("found"):
            res.reply = "I couldn't find that in the knowledge base."
        else:
            res.sources.append({"id": d["id"], "title": d["title"]})
            parts = [d["summary"]]
            if d["requirements"]:
                parts.append("You'll need: " + "; ".join(d["requirements"]) + ".")
            if d["fee"]:
                parts.append(f"Fee: {d['fee']}.")
            if d["processing_days"]:
                parts.append(f"Typical processing: {d['processing_days']} business days.")
            parts.append(f"(Source: {d['id']} {d['title']}. Fictional county, demonstration data.)")
            res.reply = " ".join(parts)

    # --- helpers --------------------------------------------------------------------------
    def _call(self, s: Session, res: TurnResult, tool: str, args: dict) -> ToolOutcome:
        out = self.rt.execute_tool(s, tool, args)
        res.steps.append({"stage": "policy", "status": "ok" if out.status in ("ok", "error") else out.status,
                          "detail": f"{tool}: " + ("allowed" if out.status in ("ok", "error") else out.reason)})
        if out.status in ("ok", "error"):
            res.steps.append({"stage": "tool", "status": out.status, "detail": f"MCP tools/call {tool} ({out.millis} ms)"})
        res.tool_calls.append({"tool": tool, "args": display_args(args), "outcome": out.status, "reason": out.reason, "millis": out.millis})
        kind = "tool_allowlist" if "allow-list" in out.reason else "budget" if "budget" in out.reason else "tool_policy"
        self._guard(res, kind, "passed" if out.status in ("ok", "error") else ("approval_required" if out.status == "pending_approval" else "blocked"),
                    f"{tool}: " + (out.reason or "allowed"))
        return out

    def _failure(self, s: Session, res: TurnResult, out: ToolOutcome) -> None:
        if out.status == "blocked" and "budget" in out.reason:
            esc = self.rt.system_escalation(s, "Tool-call budget exhausted during conversation")
            res.escalated = esc.status == "ok"
            res.reply = ("I've reached the limit on automated lookups for one conversation, so I've handed this to a human "
                         "representative who will follow up.")
        elif out.status == "blocked":
            res.reply = (f"I'm not able to do that ({out.reason}). I can help with permits, benefits, appointments, or connect you "
                         "with a representative.")
        else:
            esc = self.rt.system_escalation(s, f"Tool {out.tool} failed; automatic handoff")
            res.escalated = esc.status == "ok"
            res.reply = ("I ran into a problem retrieving that information, so I've asked a human representative to follow up. "
                         "Sorry for the inconvenience.")
        res.steps.append({"stage": "respond", "status": "degraded", "detail": "graceful failure path"})

    @staticmethod
    def _guard(res: TurnResult, kind: str, decision: str, reason: str) -> None:
        res.guardrails.append({"kind": kind, "decision": decision, "reason": reason})

    def _finish(self, session: Session, res: TurnResult, start: float, text: str) -> TurnResult:
        res.steps.append({"stage": "respond", "status": "escalated" if res.escalated else "ok",
                          "detail": "reply built from tool results only" if res.tool_calls else "reply from policy template"})
        res.latency_ms = round((time.perf_counter() - start) * 1000, 2)
        meta: dict[str, Any] = {"sources": res.sources, "escalated": res.escalated, "guardrails": res.guardrails}
        self.rt.add_message(session.id, "assistant", res.reply, meta)
        self.rt.db.execute("INSERT INTO turns (session_id, millis, created) VALUES (?,?,?)", (session.id, res.latency_ms, time.time()))
        return res

