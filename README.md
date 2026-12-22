# GIFT City Ops Assistant

A chat assistant for the GIFT City operations centre. Operators ask about four buildings in plain English.
A local 3B model, served by Ollama on CPU, answers by calling tools that read the starter-kit data. It does
not guess: code checks every number in an answer against the tool results.

```
POST /chat  {"session_id": "ops-1", "message": "Was anything wrong with the chilled water at the data centre this week?"}
→ {"answer": "...", "tool_calls": [{"name": "detect_issues", "arguments": {...}, "ok": true}], "grounded": true, ...}
```

## How to run

You need Docker Desktop, or Docker Engine with Compose v2, and about 6 GB of free disk. No GPU is needed.

```bash
git clone https://github.com/meet-hirpara/building-ops-assistant && cd building-ops-assistant
docker compose up --build
```

The first start downloads the `ollama/ollama` image (3.5 GB) and the `qwen2.5:3b` model (1.9 GB). The
`model-pull` service exits once the model is there. The API starts after that, on http://localhost:8000.
Later starts reuse both downloads.

Try it from a second terminal:

```bash
curl http://localhost:8000/health
curl -X POST http://localhost:8000/chat -H "Content-Type: application/json" \
     -d '{"session_id": "demo", "message": "What kind of building is GIFT-D1, and who is its facility manager?"}'
curl http://localhost:8000/work-orders
```

PowerShell:

```powershell
Invoke-RestMethod http://localhost:8000/chat -Method Post -ContentType 'application/json' -Body '{"session_id":"demo","message":"How much water did Tower 2 use in total on 11 December?"}'
```

Regenerate the transcript of the 10 sample queries while the stack is running:

```bash
pip install httpx && python scripts/run_samples.py      # writes transcript.md
```

Run the tests. They mock the model, so they need no Docker or Ollama:

```bash
python -m venv .venv && . .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest
```

Settings are environment variables, for example `OLLAMA_MODEL=qwen2.5:1.5b docker compose up`:
`OLLAMA_MODEL`, `NUM_CTX` (default 8192), `MAX_STEPS` (default 6). They are all listed in `app/config.py`.

## Architecture

```
            ┌──────────────────────────── api container (FastAPI) ────────────────────────────┐
 operator → │ main.py ─► agent.py: the loop ──► llm.py ──HTTP──► ollama container (qwen2.5:3b) │
            │                │                                                                  │
            │                ├─► tools.py ──► rules.py (SOPs as code) ──► data.py (CSV/JSON/MD) │
            │                └─► storage.py (SQLite on a volume: work orders + sessions)        │
            └──────────────────────────────────────────────────────────────────────────────────┘
```

| File | What it does |
|---|---|
| `app/main.py` | The three endpoints. `create_app()` takes the model client as a parameter, so tests pass in a fake. |
| `app/agent.py` | The agent loop, session memory, context budget, grounding check and work-order intent check. |
| `app/tools.py` | The six tools, their JSON schemas, and a forgiving executor for wrong argument names and bad JSON. |
| `app/rules.py` | The four SOPs as deterministic Python. |
| `app/data.py` | Loads the starter kit. Resolves "Tower 2" or "data centre" to building ids, and reads dates. |
| `app/storage.py` | SQLite: `work_orders` and `sessions` tables. |
| `app/llm.py` | About 50 lines around Ollama's `/api/chat`, plus `/health` checks. |
| `tests/` | 34 pytest tests: tools on the real data, the agent loop with a scripted fake model, the API. |
| `scripts/run_samples.py` | Sends the 10 sample queries to the running API and writes `transcript.md`. |

### The tools

| Tool | Arguments | Returns |
|---|---|---|
| `get_building` | `building` (id, name, type or `all`) | The building record from `buildings.json` |
| `query_readings` | `building`, `metric`, `start_date?`, `end_date?` | Hours, total (energy and water only), average, and min/max with times. A daily breakdown for multi-day ranges. Never raw rows. |
| `detect_issues` | `building?`, `metric?`, `start_date?`, `end_date?` | Every SOP breach: window, hours, peak, and the SOP's priority, team, actions and who to notify. Also "within limits" and "SOP does not apply" notes. |
| `search_sops` | `query` | The full text of the best 1 or 2 SOPs (keyword scoring plus metric synonyms) |
| `create_work_order` | `building`, `sop_id`, `note?` | The stored work order. Team, priority and evidence come from the SOP and the readings, not from the model. |
| `list_work_orders` | none | Work orders stored so far |

There is deliberately no tool that deletes or edits work orders.

Two decisions shape the tools.

1. **The SOP arithmetic is code, not model reasoning.** Take SOP-E04: "4 or more consecutive hours between
   20:00 and 06:00 above 45% of the weekday 08:00 to 20:00 average". A 3B model gets that wrong, and the
   2,688 rows would not fit in its context anyway. `rules.py` computes it, and the model explains the
   result. This is also why the answers to "was anything wrong" and "which building was worst" are
   reliable.
2. **Tools return what the model needs and nothing more.** `query_readings` returns about 300 characters.
   A whole-week `detect_issues` over all buildings switches to a short form and stays under 3,000
   characters. A recurring breach, such as the same rule every night, is shown once with an occurrence
   count. A test checks this size limit.

### The agent loop (`app/agent.py`, `Agent.chat`)

No agent framework is used. The loop is about 100 lines:

1. Build the prompt: system rules, session memory, recent turns that fit the budget, then the new message.
2. For up to `MAX_STEPS` (6) model calls:
   * **Tool calls.** Run each one, append the result as a `tool` message, and loop.
   * **An answer.** Check that every number in it appears in a tool result. If so, return it.
3. Save the turn and the updated memory to SQLite. Return the answer, every tool call with its arguments,
   the step count and the `grounded` flag.

How it handles the ways small models fail:

| Failure | What happens |
|---|---|
| Tool call written as text (`<tool_call>{...}</tool_call>`, fenced JSON, bare JSON) | Parsed as a tool call |
| Malformed JSON | Not executed. The model is told why and shown a correct example. Logged as `(malformed)`. |
| Unknown tool name | `{"error": "Unknown tool 'x'. Available tools: ..."}` is returned to the model |
| Wrong argument names (`building_id`, `day`, `from`) | Mapped to ours. Unknown arguments are dropped and reported. |
| Swaps a real building for one that does not exist (asked about GIFT-X9, queries GIFT-T1) | Refused in code: "The operator asked about GIFT-X9, which is not a building in the system... Do not substitute another building." |
| Missing or invalid values (unknown building, bad date, unknown metric) | A plain error the model can read and relay, for example "Unknown building 'GIFT-X9'... Known buildings: ...", or "No readings exist for 2026-12-01. The data only covers 2026-12-07 to 2026-12-13." |
| Loops | An identical repeated call is not re-run. After 2 repeats, or at the last step, the model is called **without tools** and told to answer from what it has. |
| Answers a building question without calling any tool | Sent back once: "You answered without checking any data. Call the right tool first." |
| Claims an action that never happened ("Vikram Desai has been notified", "a work order has been created") | Detected in code. There is no notification tool, and a work order counts only if `create_work_order` returned one. One retry with the facts. If the claim is still there, the sentence is removed and `grounded: false` is returned. Negated sentences such as "No work order has been raised yet" pass. |
| Invented numbers | One retry naming the unverified numbers. If they are still there, the sentences containing them are removed and `grounded: false` is returned. |
| Tool raises an exception | Caught and returned as an error. The chat never crashes. |

### Grounding

`ungrounded_numbers()` extracts every number in the answer and checks it against all numbers in the tool
results for the turn, the session memory, recent answers, the system prompt and the user's message.
Rounding is allowed, so 60.1 passes for 60.13. Digits glued to letters are names, not quantities, and are
skipped: GIFT-T1, SOP-H02, P1, PM2.5.

The prompt says the data covers 7 to 13 December, so the model can say that dates outside it have no data.
The tools themselves refuse unknown buildings and dates outside the data.

### Sessions and context strategy

Ollama is asked for an 8,192-token context. Qwen2.5-3B uses grouped-query attention with 2 KV heads, so a
full 8k cache costs only about 0.3 GB. The budget is split like this:

| Part | Budget |
|---|---|
| System prompt and tool schemas | about 1,500 tokens, fixed |
| Session memory | under 300 tokens |
| Recent turns: user and assistant text only, newest first | `HISTORY_TOKEN_BUDGET` = 1,500 tokens |
| This turn's tool results | at most 3,000 characters each, and at most 6 steps |
| Reserved for the answer | 512 tokens |

Older tool results are never re-sent. Facts from them live on in a **session memory** that is built by code
from tool results, not summarised by the model. It holds:
* the buildings discussed
* the last few findings, for example "SOP-H02 incident at GIFT-D1: 2026-12-12 14:00 to 2026-12-12 17:00 (4 h), peak 11.2 °C, 4 h above 9.0 °C; work order P1 to HVAC-Critical"
* the SOPs read
* the work orders raised

So in sample queries 4 and 5, "it" and "the work order" still resolve after the full turns have dropped out
of the history window. If a single turn still exceeds the window, `fit_to_budget()` shortens the oldest
tool results first.

Sessions are stored in SQLite with the work orders, so a conversation also survives an API restart.

### Work orders

* They are stored in SQLite on the `api-state` Docker volume, so they survive `docker compose down` and
  `up`. Only `docker compose down -v` deletes them.
* **They are created only when the user asks.** `wants_work_order()` checks the operator's own latest
  message in code: a verb (raise, create, go ahead) plus "work order" or "ticket", or a plain "yes" right
  after the assistant offered one. Negations such as "don't", "delete" and "cancel" block it. Without
  that, `create_work_order` returns an error telling the model to ask first. The model's judgement is
  never the only safeguard.
* The priority and team come from the SOP and the readings, not from the model. If the model asks for P3
  on a P1 incident, the SOP wins and a warning is returned. The description includes what the SOP
  requires, for example SOP-H02's "peak temperature and hours above 9.0 °C".
* Raising the same open incident twice returns the existing work order instead of a duplicate.

## Model choice: `qwen2.5:3b` (Qwen2.5-3B-Instruct, Q4_K_M, 1.9 GB)

* **Within the 4B limit, and it fits the hardware.** The weights are about 1.9 GB, and it runs in about
  2.5 GB of RAM. It was developed and run on an Intel i5-8350U laptop with **8 GB** of RAM, half the
  brief's 16 GB.
* **Native tool calling.** Qwen2.5 was trained for function calling, and Ollama's template for it turns
  tool calls into structured `tool_calls`. When it slips and writes the call as text, the agent parses it
  anyway.
* **A cheap long context.** The 2-KV-head GQA makes an 8k context affordable on CPU.
* **Temperature 0**, for repeatable tool choice.

Alternatives I considered but did not benchmark in the time box:
* `qwen3:4b`: likely better tool use, but slower on this CPU, and its thinking mode must be turned off.
* `llama3.2:3b`.
* `phi4-mini` (3.8B).

Switching model is one environment variable. Licence note: the 3B Qwen2.5 size is under the Qwen research
licence, not Apache 2.0, so check it before commercial use.

## What the runs on the real model showed

The first run of the 10 sample queries is kept in [transcript-run1.md](runs/transcript-run1.md).
`qwen2.5:3b` chose the right tool with the right arguments for every data question. Its mistakes were in
the wording of answers:

| Query | Mistake | Fix |
|---|---|---|
| 3, 5 | "The facility manager, Vikram Desai, has been notified": nobody was | The field was renamed `facility_manager_to_notify`. Added prompt rule 5 and the false-claim check. |
| 6 | "A work order has been created with priority P2": none was | `work_order` was renamed `sop_work_order` with `"raised": false`. Added prompt rule 6 and the false-claim check. |
| 9 | It passed `"GIFT-T1 Tower 1"` as the building. Resolution failed, so it said Tower 1 is "not a known building". | The resolver now finds an id or name inside a longer string. Test added. |
| 8 | It answered from the prompt without calling a tool, in the third person | The no-tool check, and prompt rule 8 ("speak to the operator directly") |
| 10 | The refusal was oddly worded ("provide a valid function to delete") | Prompt rule 7 says what to say instead |

The second run ([transcript-run2.md](runs/transcript-run2.md)) fixed all of those and exposed three more:

| Query | Mistake | Fix |
|---|---|---|
| 10 | It listed the work orders, then asked "Would you like to proceed with deleting it?" | The false-claim check now also catches offers or claims to delete. `list_work_orders` says it is read-only. |
| 6 | It wrote "8:00 PM" for 20:00, so the grounding check rejected the number and dropped a sentence | 12-hour times are converted to 24-hour before checking, and the prompt asks for 24-hour times |
| 7 | The answer was correct but vague, with no times or kWh | Each incident's `finding` is now a full sentence with the window, peak, average and percentage, which small models copy well |

The third run ([transcript-run3.md](runs/transcript-run3.md)) got 9 of 10 right, and one was a serious mistake:

| Query | Mistake | Fix |
|---|---|---|
| 8 | Sent back for answering without a tool, it queried **GIFT-T1** instead of GIFT-X9 and reported Tower 1's PM2.5 as the answer | If the operator names a building id that does not exist, any tool call for a *different* building is refused with "Do not substitute another building". This check is in code (`substituted_building`), not in the prompt. |
| 5 | It repeated an instruction from the tool result to the operator ("The next step is to tell the operator...") | The result now states a fact instead: "notification: None sent... Please contact Vikram Desai directly." |

The fourth run ([transcript-run4.md](runs/transcript-run4.md)) fixed query 8. Two weaknesses remained:

| Query | Mistake | Fix |
|---|---|---|
| 4 | Paraphrasing SOP-H02, it mixed up the 7.5 to 9.0 °C band ("log it") with the above-9.0 °C band | Prompt rule 8: quote the line that applies word for word, and do not paraphrase thresholds. The `**bold**` markdown was also stripped from SOP text. |
| 5 | It said the work order was created but left out the id | Code appends "Work order id: WO-0001." whenever a created id is missing from the answer |

Each fix has a test where code is involved. `transcript.md` is the final run. Across the runs the model
always picked the right tool. Its arguments were wrong only on queries 9 and 8: "GIFT-T1 Tower 1", and the
swapped building. The rest of the problems were in how it worded answers. Most fixes are checks in code,
because prompt rules alone did not hold for a 3B model.

## Notes on the data

* **GIFT-D1 night water.** SOP-W01 excludes only residential buildings. GIFT-D1's flow is 1.4 to 1.8 kl/h
  every night, so a literal reading flags a P1 "leak" on all 7 nights. The tool reports it literally, as
  one collapsed incident with `occurrences: 7`. A data centre, though, is never "close to empty" at night.
  I would ask the operations team whether SOP-W01 should exclude data centres.
* **GIFT-T2 chilled water** reached 8.4 °C for one hour on 2026-12-08. That is the "log it, no work order"
  band, and the tool says so.
* **The 13:00 reading means the hour starting at 13:00.** Hour windows such as 00:00 to 06:00 are read as
  the hours starting 00:00 to 05:00.
* **A start date with no end date means that one day.**

## Known limitations

* **Speed.** On a laptop CPU, each model step takes tens of seconds and a question takes about 30 to 120
  seconds. Ollama keeps the model loaded for 60 minutes, and `/health` shows `model_loaded`.
* **Intent detection is a keyword rule.** "Raise it" without the words "work order" is not recognised. A
  "yes" is recognised only right after an offer.
* **The checks are narrow.** The grounding check works on numbers. The claim check covers notifications,
  work orders and deletion. Neither can catch a misread sentence: in one run the model summarised SOP-H02's
  "7.5 to 9.0 °C for one hour: log it" as "log the issue if it lasts more than one hour". Removing
  sentences can leave an answer that is correct but incomplete.
* **The level of detail varies from run to run, even at temperature 0, because the prompt changes between
  runs.** In the final transcript, queries 6 and 7 are correct but leave out the peak value and the time
  window that runs 3 and 4 included. Query 3 repeats the SOP actions. The facts the model needs are always
  in the tool result, under `finding`. A larger model, or a final step that fills a template from that
  field, would make answers consistent.
* **`search_sops` is keyword scoring.** That is fine for 4 SOPs. It would need embeddings for hundreds.
* **Single process.** SQLite with a lock, and `OLLAMA_NUM_PARALLEL=1`. Concurrent chats queue.
* **No authentication** on the API.
* **The image is `ollama/ollama:latest`.** I would pin a tested version for production.

## With another day

* A small evaluation harness: the 10 sample queries plus about 30 variations, each with expected tool
  calls and expected numbers, run against 2 or 3 candidate models (`qwen2.5:3b`, `qwen3:4b`,
  `phi4-mini`), to choose the model on evidence.
* Constrained decoding, using Ollama's `format` with a JSON schema, for tool arguments.
* A "notify facility manager" tool, and work-order status updates restricted to authorised users.
* Streaming responses, and caching the system prompt's KV state to cut latency on CPU.
* Embedding-based SOP search, and SOP text loaded straight into rules from a config instead of
  hand-written Python.

## How I used AI assistants

I built this with Claude Code (Anthropic) as a pair programmer, in a voice and chat session.
* I set the requirements and constraints: the brief, my laptop's limits, and code I must be able to
  explain.
* Claude Code read the starter kit, scanned the CSV for every SOP breach to get ground truth for the tests,
  proposed the design (SOPs as code, no framework, memory built from tool results), wrote the code and
  tests, and set up Docker.
* I had it explain the code file by file and trace a real question through every function, so that I can
  explain the agent loop, the context strategy and the grounding check myself.

## Time log

See [TIME_LOG.md](TIME_LOG.md).
