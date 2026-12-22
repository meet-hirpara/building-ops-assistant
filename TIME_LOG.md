# Time log

All times are IST on 2026-12-20. I worked with Claude Code as a pair programmer (see the README).

| Time | Minutes | Activity |
|---|---|---|
| 13:20 – 13:41 | 21 | Read the brief and the starter kit. Scanned the CSV for every SOP breach to get ground truth. Checked the laptop: no Docker or Ollama, 8 GB RAM. Chose the design and the model. |
| 13:41 – 14:00 | 19 | Code: `data.py`, `rules.py` (SOPs as code), `tools.py`, `storage.py`, `agent.py`, `llm.py`, `main.py`. 30 tests with a mocked model. Dockerfile and compose. |
| 13:30 – 14:15 | (parallel) | Installed Docker Desktop and started it. First `docker compose up`: the 3.5 GB Ollama image took about 12 minutes, the 1.9 GB model about 3.5 minutes. |
| 14:00 – 14:18 | 18 | README draft while the images downloaded. Smoke test: `/health` ok, query 1 correct. |
| 14:18 – 14:25 | 7 | Run 1 of the 10 sample queries on `qwen2.5:3b`. |
| 14:25 – 14:30 | 5 | Fixed the claimed notifications and work orders, the building-name resolution, and the no-tool answers. Tests added. |
| 14:30 – 14:38 | 8 | Run 2. |
| 14:38 – 14:41 | 3 | Fixed the deletion offer, 12-hour times, and vague findings. |
| 14:41 – 14:51 | 10 | Run 3. |
| 14:51 – 14:53 | 2 | Added the guard against swapping in another building. Reworded the work-order result. |
| 14:53 – 15:01 | 8 | Run 4. |
| 15:01 – 15:10 | 9 | Fixed SOP quoting and the missing work-order id. Tried queries 3 to 5. |
| 15:10 – 15:20 | 10 | Final run, which is `transcript.md`. README and this log. |

**Total: about 2 hours of wall-clock time**, inside the 4-hour limit. Roughly 40 minutes were design and
first code, 50 minutes were testing on the real model and fixing what it got wrong (most of it waiting
for CPU inference), and 30 minutes were documentation. I spent the time I had left in the limit on the
model-in-the-loop iterations rather than on new features. What I would do next is in the README under
"With another day".
