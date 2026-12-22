"""Sends the 10 sample queries to a running API and writes transcript.md.

Usage:  python scripts/run_samples.py [http://localhost:8000]
Queries 3, 4 and 5 share one session, as sample_queries.md asks. The others each get a new one.
"""
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
RUN = datetime.now().strftime("%H%M%S")


def queries() -> list[str]:
    text = (ROOT / "data" / "sample_queries.md").read_text(encoding="utf-8")
    return re.findall(r"^\d+\.\s+(.*)$", text, re.M)


def main() -> None:
    http = httpx.Client(timeout=900)
    health = http.get(f"{BASE}/health").json()
    out = ["# Transcript: the 10 sample queries", "",
           f"Run against `{BASE}` on {datetime.now():%Y-%m-%d %H:%M} IST, model `{health.get('model')}`, "
           "on a laptop CPU (Intel i5-8350U, 8 GB RAM). Queries 3, 4 and 5 share one session.", ""]
    for n, q in enumerate(queries(), start=1):
        session = f"sample-{RUN}-q3" if n in (3, 4, 5) else f"sample-{RUN}-q{n}"
        req = {"session_id": session, "message": q}
        t0 = time.monotonic()
        resp = http.post(f"{BASE}/chat", json=req)
        body = resp.json()
        print(f"Q{n} ({time.monotonic() - t0:.0f}s): {body.get('answer', body)}\n", flush=True)
        out += [f"## {n}. {q}", "", "**Request**", "", "```json", json.dumps(req, indent=2), "```", "",
                "**Answer**", "", f"> {body.get('answer', '(error)')}", "",
                "**Full response**", "", "```json", json.dumps(body, indent=2, ensure_ascii=False), "```", ""]
    wos = http.get(f"{BASE}/work-orders").json()
    out += ["## GET /work-orders after the run", "", "```json", json.dumps(wos, indent=2, ensure_ascii=False), "```", ""]
    (ROOT / "transcript.md").write_text("\n".join(out), encoding="utf-8")
    print("Wrote transcript.md")


if __name__ == "__main__":
    main()
