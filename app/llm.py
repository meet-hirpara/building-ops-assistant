"""A thin client for Ollama's /api/chat. Tests replace it with a scripted fake."""
import httpx

from . import config


class OllamaClient:
    def __init__(self, url: str = config.OLLAMA_URL, model: str = config.OLLAMA_MODEL):
        self.url = url.rstrip("/")
        self.model = model
        self.http = httpx.Client(timeout=config.LLM_TIMEOUT_S)

    def chat(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        """Returns Ollama's assistant message: {"role", "content", "tool_calls"?}."""
        body = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": "60m",
            "options": {"temperature": 0, "num_ctx": config.NUM_CTX},
        }
        if tools:
            body["tools"] = tools
        r = self.http.post(f"{self.url}/api/chat", json=body)
        r.raise_for_status()
        return r.json()["message"]

    def health(self) -> dict:
        """Is Ollama up, is the model pulled, is it loaded in memory?"""
        out = {"model": self.model, "ollama_reachable": False, "model_pulled": False, "model_loaded": False}
        try:
            tags = self.http.get(f"{self.url}/api/tags", timeout=5).json()
            out["ollama_reachable"] = True
            out["model_pulled"] = any(_same(m["name"], self.model) for m in tags.get("models", []))
            ps = self.http.get(f"{self.url}/api/ps", timeout=5).json()
            out["model_loaded"] = any(_same(m["name"], self.model) for m in ps.get("models", []))
        except (httpx.HTTPError, ValueError):
            pass
        return out

    def warm_up(self) -> None:
        """Loads the model into memory so the first real question is not slower than the rest."""
        try:
            self.http.post(f"{self.url}/api/generate",
                           json={"model": self.model, "prompt": "", "keep_alive": "60m",
                                 "options": {"num_ctx": config.NUM_CTX}})
        except httpx.HTTPError:
            pass


def _same(a: str, b: str) -> bool:
    norm = lambda s: s if ":" in s else s + ":latest"  # noqa: E731
    return norm(a) == norm(b)
