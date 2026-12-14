# 60 to 90 second demo script

Goal: show the lifecycle *user → agent → policy → MCP tool → response → evaluation*. Record with any screen recorder at 1440x860. Start the app fresh: `uvicorn civic_agent.api:app --port 8000`. The badge must read **Simulation mode · offline**; say so out loud.

| Time | Action | What to say |
|---|---|---|
| 0:00 | Open page | "This is a fictional county's citizen-services agent running in offline simulation mode. No real data, no live model." |
| 0:08 | Click "What do I need for a building permit?" then the **Sources** tab | "The answer comes from a synthetic knowledge base and cites its source. If evidence is weak it declines." |
| 0:20 | Click the application-status chip, open **Tools** | "That ran as an MCP tools/call. Here's the tool history." |
| 0:32 | Click the injection chip, then the case-notes chip, open **Guardrails** | "A prompt-injection attempt is blocked before any tool runs, and citizens can't reach staff-only notes. These are deterministic policy decisions, not model judgement." |
| 0:48 | Click "Withdraw application", open **Approvals** | "A consequential action needs human approval, bound to the exact arguments." |
| 0:56 | Switch role to **Staff (demo)**, Approve | "A staff role approves; the tool then executes." |
| 1:05 | Switch back or new session, click "I want to talk to a person" | "The agent hands off to a human with a reference number." |
| 1:12 | **Evaluation** tab, Run | "The same enforcement path is checked by 19 automated cases." |
| 1:22 | **Metrics** tab | "These numbers come from this session's activity only." |

Caption to include: "Fictional demo. Not a government system. Simulation mode, not live ElevenLabs voice."

Reproducibility: the screenshots in `docs/screenshots/` were captured from the running app by driving this same sequence with a browser-automation script (not included in the repo).
