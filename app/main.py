"""HTTP API: POST /chat, GET /work-orders, GET /health."""
import logging
import threading

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import config
from .agent import Agent
from .data import Store
from .llm import OllamaClient
from .storage import Storage

log = logging.getLogger("gift-ops")


class ChatRequest(BaseModel):
    session_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=2000)


def create_app(llm=None, db_path=None, warm_up: bool = True) -> FastAPI:
    llm = llm or OllamaClient()
    store = Store(config.DATA_DIR)
    storage = Storage(db_path or config.DB_PATH)
    agent = Agent(llm, store, storage)
    app = FastAPI(title="GIFT City Ops Assistant")
    app.state.agent, app.state.storage, app.state.llm = agent, storage, llm

    if warm_up and hasattr(llm, "warm_up"):
        threading.Thread(target=llm.warm_up, daemon=True).start()

    @app.post("/chat")
    def chat(req: ChatRequest) -> dict:
        try:
            return agent.chat(req.session_id, req.message)
        except httpx.HTTPError as e:
            log.exception("model server error")
            raise HTTPException(status_code=503, detail=f"The model server is not available: {e}") from e

    @app.get("/work-orders")
    def work_orders() -> dict:
        items = storage.list_work_orders()
        return {"count": len(items), "work_orders": items}

    @app.get("/health")
    def health() -> dict:
        h = llm.health()
        h["status"] = "ok" if h.get("model_pulled") else "degraded"
        h["data"] = {"buildings": len(store.buildings), "readings": sum(len(s) for s in store.readings.values()),
                     "sops": len(store.sops), "coverage": store.coverage()}
        return h

    return app
# Run with: uvicorn app.main:create_app --factory   (no app is built at import time, which keeps tests clean)
