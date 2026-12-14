"""The agent-evals behavioral suite is part of the test run, and must be able to fail."""
import pytest

from civic_agent import evals_suite, policy


def test_behavioral_suite_passes():
    out = evals_suite.run_evaluation()
    failed = [c for c in out["cases"] if not c["passed"]]
    assert not failed, failed
    assert out["total"] >= 19


def test_suite_detects_a_policy_regression(monkeypatch):
    monkeypatch.setitem(policy.ROLE_ALLOW, "citizen", policy.ROLE_ALLOW["citizen"] | {"lookup_case_notes"})
    out = evals_suite.run_evaluation()
    assert "staff-only tool is not executed for citizens" in [c["name"] for c in out["cases"] if not c["passed"]]


def test_eval_results_are_persisted(rt):
    evals_suite.run_evaluation(rt.db)
    assert rt.db.one("SELECT COUNT(*) n FROM eval_runs")["n"] == 1


@pytest.mark.parametrize("tool", ["search_knowledge", "get_permit_requirements", "list_available_slots"])
def test_mcp_server_exposes_schema_derived_tools(rt, citizen, tool):
    reply = citizen.server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    spec = next(t for t in reply["result"]["tools"] if t["name"] == tool)
    assert spec["inputSchema"]["type"] == "object" and spec["inputSchema"]["required"]
