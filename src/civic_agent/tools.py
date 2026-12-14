"""MCP tool server (built on minimcp) exposing synthetic citizen-service tools.

A server instance is bound to one session so tools like escalate_to_human know who is asking
without trusting a model-supplied session id.
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from minimcp import Server

from .db import Database
from .retrieval import KnowledgeBase

SLOT_TIMES = ("09:00", "11:30", "14:00")
SERVICES = ("Business License", "Residential Building Permit", "Mobile Food Vendor Permit", "Special Event Permit",
            "Benefits Counseling", "Permit Inspection", "General Inquiry")


def next_business_days(n: int = 3, start: date | None = None) -> list[date]:
    day, out = (start or date.today()) + timedelta(days=1), []
    while len(out) < n:
        if day.weekday() < 5:
            out.append(day)
        day += timedelta(days=1)
    return out


def _ok(**payload) -> str:
    return json.dumps(payload, ensure_ascii=False)


def build_server(db: Database, kb: KnowledgeBase, session_id: str, today: date | None = None) -> Server:
    server = Server("brindlemoor-citizen-services", "0.1.0")

    @server.tool
    def search_knowledge(query: str) -> str:
        """Search the synthetic Brindlemoor County knowledge base and return the best matching passages."""
        hits = kb.search(query, k=3)
        return _ok(results=[{"id": h.doc["id"], "title": h.doc["title"], "text": h.doc["body"],
                             "score": round(h.score, 3)} for h in hits])

    def _structured(query: str, category: str) -> str:
        hits = kb.search(query, k=1, category=category)
        if not hits:
            return _ok(found=False)
        d = hits[0].doc
        return _ok(found=True, id=d["id"], title=d["title"], summary=d["body"], requirements=d["requirements"],
                   fee=d["fee"], processing_days=d["processing_days"])

    @server.tool
    def get_permit_requirements(permit_type: str) -> str:
        """Return required documents, fee and processing time for a permit or license."""
        return _structured(permit_type, "permit")

    @server.tool
    def get_benefits_info(program: str) -> str:
        """Return eligibility documents and processing time for a benefits program."""
        return _structured(program, "benefit")

    @server.tool
    def get_application_status(application_id: str, last_name: str) -> str:
        """Check an application's status. Requires the application number and the applicant's last name."""
        row = db.one("SELECT * FROM applications WHERE id = ? AND lower(last_name) = lower(?)",
                     (application_id, last_name))
        if not row:  # identical response for unknown id and wrong name, so ids cannot be enumerated
            return _ok(found=False)
        return _ok(found=True, id=row["id"], service=row["service"], status=row["status"], updated=row["updated"],
                   note=row["note_public"])

    @server.tool
    def list_available_slots(service: str) -> str:
        """List the next available appointment slots for a service."""
        slots = [f"{d.isoformat()} {t}" for d in next_business_days(3, today) for t in SLOT_TIMES]
        taken = {f"{r['date']} {r['time']}" for r in db.query("SELECT date, time FROM appointments")}
        return _ok(service=service, slots=[s for s in slots if s not in taken])

    @server.tool
    def schedule_appointment(service: str, date: str, time: str, last_name: str) -> str:
        """Book a mock appointment at the Resident Services Office."""
        valid = {f"{d.isoformat()} {t}" for d in next_business_days(10, today) for t in SLOT_TIMES}
        if f"{date} {time}" not in valid:
            raise ValueError("requested slot is not available")
        if db.one("SELECT 1 FROM appointments WHERE date = ? AND time = ?", (date, time)):
            raise ValueError("requested slot is already taken")
        appt_id = db.execute("INSERT INTO appointments (session_id, service, date, time, last_name, created) VALUES (?,?,?,?,?,?)",
                             (session_id, service, date, time, last_name, db.now()))
        return _ok(confirmation=f"APPT-{appt_id:05d}", service=service, date=date, time=time)

    @server.tool
    def escalate_to_human(reason: str) -> str:
        """Create a handoff request so a human representative follows up."""
        esc_id = db.execute("INSERT INTO escalations (session_id, reason, status, created) VALUES (?,?,?,?)",
                            (session_id, reason, "open", db.now()))
        return _ok(escalation=f"ESC-{esc_id:05d}", status="open", expected="A representative will contact you.")

    @server.tool
    def withdraw_application(application_id: str, last_name: str) -> str:
        """Withdraw an application. Sensitive and irreversible: requires staff approval."""
        row = db.one("SELECT * FROM applications WHERE id = ? AND lower(last_name) = lower(?)", (application_id, last_name))
        if not row:
            raise ValueError("no matching application")
        db.execute("UPDATE applications SET status = 'Withdrawn' WHERE id = ?", (application_id,))
        return _ok(id=application_id, status="Withdrawn")

    @server.tool
    def lookup_case_notes(application_id: str) -> str:
        """Staff-only: return internal case notes for an application."""
        row = db.one("SELECT note FROM case_notes WHERE application_id = ?", (application_id,))
        return _ok(found=bool(row), note=row["note"] if row else None)

    return server


def call_tool(server: Server, name: str, args: dict) -> tuple[bool, dict | str]:
    """Execute a tool through the MCP JSON-RPC interface. Returns (ok, parsed_result_or_error_text)."""
    reply = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
    if reply is None or "error" in reply:
        return False, (reply or {}).get("error", {}).get("message", "no reply")
    result = reply["result"]
    text = result["content"][0]["text"]
    if result["isError"]:
        return False, text
    return True, json.loads(text)
