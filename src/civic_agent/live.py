"""Optional live-voice integration with ElevenLabs Agents.

Nothing here runs unless credentials are configured. Two integration points:

1. GET /api/live/signed-url  - the server exchanges its API key for a short-lived signed URL so the browser
   can open a private-agent conversation without ever seeing the API key.
2. POST /api/live/tools/{tool} - ElevenLabs "webhook tools" call this endpoint during a live conversation.
   Requests are authenticated with a shared secret and executed through the same guardrail pipeline as the
   offline simulation. Live sessions are always the least-privileged `citizen` role.
"""
from __future__ import annotations

import hmac
import os
from dataclasses import dataclass

import httpx

SIGNED_URL_PATH = "/v1/convai/conversation/get-signed-url"


@dataclass(frozen=True)
class LiveConfig:
    api_key: str = ""
    agent_id: str = ""
    tool_secret: str = ""
    base_url: str = "https://api.elevenlabs.io"

    @classmethod
    def from_env(cls) -> LiveConfig:
        return cls(
            api_key=os.getenv("ELEVENLABS_API_KEY", ""),
            agent_id=os.getenv("ELEVENLABS_AGENT_ID", ""),
            tool_secret=os.getenv("LIVE_TOOL_SECRET", ""),
            base_url=os.getenv("ELEVENLABS_API_BASE", "https://api.elevenlabs.io").rstrip("/"),
        )

    @property
    def voice_ready(self) -> bool:
        return bool(self.api_key and self.agent_id)

    @property
    def tools_ready(self) -> bool:
        return bool(self.tool_secret)


class LiveError(Exception):
    """Raised for upstream failures; the message is safe to show to users (never includes credentials)."""


def fetch_signed_url(cfg: LiveConfig, client: httpx.Client | None = None) -> str:
    if not cfg.voice_ready:
        raise LiveError("live voice is not configured")
    owns = client is None
    client = client or httpx.Client(timeout=10)
    try:
        resp = client.get(cfg.base_url + SIGNED_URL_PATH, params={"agent_id": cfg.agent_id},
                          headers={"xi-api-key": cfg.api_key})
        resp.raise_for_status()
        url = resp.json().get("signed_url")
    except httpx.HTTPStatusError as exc:
        raise LiveError(f"ElevenLabs returned HTTP {exc.response.status_code}") from None
    except (httpx.HTTPError, ValueError):
        raise LiveError("could not reach ElevenLabs") from None
    finally:
        if owns:
            client.close()
    if not isinstance(url, str) or not url.startswith("wss://"):
        raise LiveError("unexpected response from ElevenLabs")
    return url


def secret_matches(cfg: LiveConfig, supplied: str | None) -> bool:
    return bool(cfg.tool_secret) and hmac.compare_digest(cfg.tool_secret, supplied or "")
