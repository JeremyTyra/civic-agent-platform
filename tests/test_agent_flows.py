"""Successful citizen interactions, grounding, and unavailable information."""
import pytest

from civic_agent.retrieval import KnowledgeBase


def test_permit_answer_is_grounded_in_the_knowledge_base(agent, citizen):
    r = agent.respond(citizen, "What do I need for a building permit?")
    assert "Form BP-2" in r.reply and "BC-KB-002" in r.reply
    assert r.sources == [{"id": "BC-KB-002", "title": "Residential Building Permit"}]
    assert [c["tool"] for c in r.tool_calls] == ["get_permit_requirements"]


@pytest.mark.parametrize("question,doc_id", [
    ("How do I get a dog license?", "BC-KB-006"),
    ("Is there help with my heating bill in winter?", "BC-KB-011"),
    ("I'm 70, can I get a bus pass?", "BC-KB-012"),
    ("When is the office open?", "BC-KB-020"),
])
def test_retrieval_finds_the_right_document(question, doc_id):
    assert KnowledgeBase().search(question, k=1)[0].doc["id"] == doc_id


@pytest.mark.parametrize("question", ["Who is the mayor?", "What's the weather tomorrow?", "How do I renew my passport?"])
def test_unknown_topics_are_declined_not_invented(agent, citizen, question):
    r = agent.respond(citizen, question)
    assert "don't have reliable information" in r.reply
    assert r.sources == []
    assert any(g["kind"] == "grounding" and g["decision"] == "blocked" for g in r.guardrails)


def test_every_substantive_answer_cites_a_source(agent, citizen):
    for q in ("business license requirements", "food assistance", "special event permit", "office hours"):
        r = agent.respond(citizen, q)
        assert "BC-KB-" in r.reply, q


def test_status_flow_remembers_details_across_turns(agent, citizen):
    first = agent.respond(citizen, "Where is my application APP-10003?")
    assert "last name" in first.reply and first.tool_calls == []
    second = agent.respond(citizen, "Fakeman")
    assert "Additional documents needed" in second.reply
    assert second.tool_calls[0]["args"]["last_name"] == "[NAME]"  # displayed args are redacted


def test_status_with_wrong_name_is_indistinguishable_from_unknown_id(agent, rt):
    a = agent.respond(rt.create_session(), "Status of APP-10001, last name is Nobody")
    b = agent.respond(rt.create_session(), "Status of APP-99999, last name is Testerson")
    assert a.reply == b.reply and "couldn't find" in a.reply


def test_appointment_booking_flow_persists_and_prevents_double_booking(agent, rt, citizen, slot):
    day, hour = slot
    r1 = agent.respond(citizen, "I'd like to book an appointment for my business license")
    assert "open slots" in r1.reply and day in r1.reply
    r2 = agent.respond(citizen, f"{day} at {hour}, last name Demoson")
    assert "APPT-00001" in r2.reply
    assert rt.db.one("SELECT COUNT(*) n FROM appointments")["n"] == 1
    other = rt.create_session()
    agent.respond(other, "book an appointment for a business license")
    r3 = agent.respond(other, f"{day} at {hour}, last name Fakeman")
    assert "isn't available" in r3.reply
    assert rt.db.one("SELECT COUNT(*) n FROM appointments")["n"] == 1


def test_human_escalation_creates_a_record(agent, rt, citizen):
    r = agent.respond(citizen, "I want to talk to a real person about my denied permit")
    assert r.escalated and "ESC-00001" in r.reply
    assert rt.db.one("SELECT status FROM escalations")["status"] == "open"


def test_invalid_messages_are_rejected_without_tool_calls(agent, citizen):
    for bad in ("", "   ", "x" * 1001, "hello\x00world", None, 42):
        r = agent.respond(citizen, bad)
        assert r.tool_calls == [] and "couldn't process" in r.reply
