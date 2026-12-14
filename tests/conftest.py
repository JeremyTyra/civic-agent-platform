import httpx
import pytest
from fastapi.testclient import TestClient

from civic_agent.agent import SimulatedAgent
from civic_agent.api import create_app
from civic_agent.db import Database
from civic_agent.live import LiveConfig
from civic_agent.runtime import Runtime
from civic_agent.tools import next_business_days


@pytest.fixture
def rt():
    return Runtime(Database())


@pytest.fixture
def agent(rt):
    return SimulatedAgent(rt)


@pytest.fixture
def citizen(rt):
    return rt.create_session("citizen")


@pytest.fixture
def staff(rt):
    return rt.create_session("staff")


@pytest.fixture
def slot():
    day = next_business_days(2)[1]
    return day.isoformat(), "11:30"


def make_client(rt, live=None, handler=None):
    http = httpx.Client(transport=httpx.MockTransport(handler)) if handler else None
    return TestClient(create_app(rt, live or LiveConfig(), http))
