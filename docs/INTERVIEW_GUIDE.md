# Interview guide: civic-agent-platform

Use this to explain the project honestly and confidently. Rule of thumb: lead with the *design*, be precise about what is simulated, and volunteer the limitations before you are asked.

## 30-second pitch

"It's a reference implementation of a citizen-services agent for a fictional county. The interesting part isn't the chat. It's that every tool call goes through one enforcement path: a deterministic policy layer, then an MCP tool call, then an audit log. Sensitive actions need a human to approve, weak evidence means the agent declines, and an eval suite drives the same path. The offline agent is a deterministic router, not an LLM, so the demo is reproducible. There's an optional ElevenLabs voice path I built from the docs but haven't run against a live account."

## Code map

| File | What it does | Be ready to explain |
|---|---|---|
| `agent.py` | `SimulatedAgent.respond`: validate, injection screen, intent, tool calls, reply from tool results | Why replies are built only from tool results |
| `runtime.py` | `Runtime.execute_tool`: the single enforcement path; approvals; budget handling | Why one path, how approvals bind to args |
| `policy.py` | Builds an agent-guardrails `Policy` per role | Allow-lists, validators, budgets, sensitive tools |
| `tools.py` | MCP server (minimcp) with 9 tools; `call_tool` uses JSON-RPC `tools/call` | Why go through MCP even in-process |
| `retrieval.py` | BM25 over synthetic KB with score + coverage | The false-positive on "permit" |
| `safety.py` | Injection regexes, redaction, input validation | Heuristic, not a complete defense |
| `db.py` | SQLite tables for sessions, messages, tool events, audit, approvals, escalations, evals | Metrics are derived from these |
| `live.py` / `api.py` | ElevenLabs signed URL, webhook tools with shared secret | Why the key stays server-side |
| `evals_suite.py` | 19 agent-evals cases, fresh runtime per case | What the evals can and cannot prove |

## Five likely technical questions

### 1. Why is policy enforcement outside the model, and how do you know it can't be bypassed?

**Answer.** A model can be persuaded; code can't. `Runtime.execute_tool` is the only function that runs a tool, and it checks the role allow-list, validates arguments, spends budget, and requires approval for sensitive tools *before* calling MCP. The simulated agent and the ElevenLabs webhook both call it, so switching to a live model doesn't open a side door. Evidence: tests for unauthorized tools, plus a mutation check where I loosened the policy and saw 2 eval cases fail. **Limit:** this protects tool actions. It doesn't stop a live model from saying something wrong in text; that needs grounding instructions, output checks and monitoring.

### 2. Your offline agent isn't an LLM. Isn't that a cheat?

**Answer.** It's a deliberate, disclosed choice: a deterministic router makes the demo and the evals reproducible without paid keys, and it isolates what I'm demonstrating (orchestration, policy, grounding, audit). The UI and API label `simulation`. What transfers to a real LLM is everything around it: the enforcement path, tools, approvals, budgets, redaction and the eval harness. What does not transfer is language quality, which I haven't measured.

### 3. How does grounding work and where does it fail?

**Answer.** Retrieval is BM25 over 13 synthetic documents. The agent answers only if the top hit passes a minimum score and a term-coverage threshold; otherwise it declines and offers a human. Reply text comes from tool results, so it can't invent fees. Failure mode I found in testing: "How do I renew my passport?" originally matched the parking-permit document through the word "permit". I widened the stop-list, but lexical retrieval will always have this class of error. A production system would use embeddings plus a reranker and evaluate with real questions.

### 4. How do approvals and the budget work, and what attack do they stop?

**Answer.** `withdraw_application` is a sensitive tool. A citizen request creates an approval row bound to the exact arguments; a staff-role session must approve via the API, which checks the approver's role, then the runtime re-runs the call. That stops replay against a different application and self-approval by a citizen. The budget (8 model-facing calls per session; 2 appointments; 3 escalations) stops runaway loops and abuse; when it is exhausted the runtime itself creates an escalation so the resident isn't stranded. **Limit:** the staff role is a demo dropdown. Real deployment needs authentication.

### 5. Walk me through the ElevenLabs integration and what you haven't verified.

**Answer.** Voice and the model live at ElevenLabs. My server does two things: `GET /api/live/signed-url` calls ElevenLabs' get-signed-url endpoint with the API key so the browser never sees it, and `POST /api/live/tools/{tool}` receives webhook tool calls. The webhook requires a shared secret (constant-time compare), is off if no secret is set, forces the citizen role, and routes through the same `execute_tool`. Unit tests use a mocked HTTP client. **Not verified:** I haven't run it against a real account, and I haven't confirmed the exact dynamic-variable name for the conversation ID. I'd say that plainly, then describe how I'd verify it: create the agent, run one call, and check the audit log for the tool events.

## Questions to expect and short answers

- **What would you change first for a real agency?** Authentication, persistent encrypted storage, and an authorization boundary with the right compliance program.
- **What do the 19 evals prove?** That the guardrails, approvals, budget and grounding behave as specified against the deterministic agent. Not model quality.
- **Why MCP?** A standard tool boundary: the same tool server can be used by other agents, and every call is a uniform, loggable request.
- **What's the AI-assistance story?** Most code was AI-assisted. I specified requirements, ran everything, and tests surfaced real bugs (e.g., stored messages leaking the last name) which were fixed.
- **What would you build next?** An LLM-backed orchestrator behind the same enforcement path and an eval suite that scores it.

## Things you should *not* claim

No FedRAMP or accreditation; no production readiness; no measured usage, latency or business impact for this project; no verified live ElevenLabs run (until you do one).

## Practice drill

Run the app, follow the offline demo in the README, and for each step say which file handled it and which guardrail fired. Then open `runtime.py` and trace `execute_tool` line by line until you can do it without notes.
