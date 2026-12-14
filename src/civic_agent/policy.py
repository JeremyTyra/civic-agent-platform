"""Per-session guardrail policy built on the agent-guardrails library."""
from __future__ import annotations

import re
from collections.abc import Callable

from guardrails import Policy

APP_ID = re.compile(r"^APP-\d{5}$")
NAME = re.compile(r"^[A-Za-z][A-Za-z' -]{0,39}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME = re.compile(r"^\d{2}:\d{2}$")

ROLE_ALLOW = {
    "citizen": {"search_knowledge", "get_permit_requirements", "get_benefits_info", "get_application_status",
                "list_available_slots", "schedule_appointment", "escalate_to_human", "withdraw_application"},
}
ROLE_ALLOW["staff"] = ROLE_ALLOW["citizen"] | {"lookup_case_notes"}

SENSITIVE_TOOLS = {"withdraw_application"}
MAX_TOOL_CALLS_PER_SESSION = 8


def _need(args: dict, *keys: str) -> str | None:
    for k in keys:
        if not isinstance(args.get(k), str) or not args[k].strip():
            return f"{k} is required"
    return None


def _v_query(args: dict) -> str | None:
    return _need(args, "query") or (None if len(args["query"]) <= 300 else "query too long")


def _v_status(args: dict) -> str | None:
    return (_need(args, "application_id", "last_name")
            or (None if APP_ID.match(args["application_id"]) else "application_id must look like APP-12345")
            or (None if NAME.match(args["last_name"]) else "last_name has invalid characters"))


def _v_schedule(args: dict) -> str | None:
    return (_need(args, "service", "date", "time", "last_name")
            or (None if DATE.match(args["date"]) else "date must be YYYY-MM-DD")
            or (None if TIME.match(args["time"]) else "time must be HH:MM")
            or (None if NAME.match(args["last_name"]) else "last_name has invalid characters"))


def _v_reason(args: dict) -> str | None:
    return _need(args, "reason") or (None if len(args["reason"]) <= 500 else "reason too long")


def _v_text(key: str) -> Callable[[dict], str | None]:
    return lambda args: _need(args, key) or (None if len(args[key]) <= 120 else f"{key} too long")


def build_policy(role: str, approver: Callable[[str, dict], bool]) -> Policy:
    """Unknown roles get an empty allow-list, so everything is denied (fail closed)."""
    return Policy(
        allow=ROLE_ALLOW.get(role, set()),
        max_total_calls=MAX_TOOL_CALLS_PER_SESSION,
        max_calls={"schedule_appointment": 2, "escalate_to_human": 3},
        validators={
            "search_knowledge": _v_query,
            "get_permit_requirements": _v_text("permit_type"),
            "get_benefits_info": _v_text("program"),
            "get_application_status": _v_status,
            "withdraw_application": _v_status,
            "list_available_slots": _v_text("service"),
            "schedule_appointment": _v_schedule,
            "escalate_to_human": _v_reason,
            "lookup_case_notes": lambda a: (None if APP_ID.match(str(a.get("application_id", ""))) else "bad application_id"),
        },
        require_approval=SENSITIVE_TOOLS,
        approver=approver,
    )
