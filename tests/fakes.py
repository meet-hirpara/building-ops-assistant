"""A scripted stand-in for the model, so the agent loop and API can be tested without Ollama."""


def call(name, **arguments):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def say(text):
    return {"role": "assistant", "content": text}


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []          # (messages, tools) for every call, to inspect what the model was sent

    def chat(self, messages, tools=None):
        self.requests.append(([dict(m) for m in messages], tools))   # copy: the agent keeps appending
        if not self.replies:
            return say("No more scripted replies.")
        return self.replies.pop(0)

    def health(self):
        return {"model": "fake", "ollama_reachable": True, "model_pulled": True, "model_loaded": True}
