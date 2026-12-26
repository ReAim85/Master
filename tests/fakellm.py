"""A scripted LLM for the check tests: no network. Each chat() pops the next reply and records the request."""

import copy
import json

from tests import gitrepo  # noqa: F401  (puts tools/crosscheck on sys.path)

import llm  # noqa: E402


def verdict_call(verdict, evidence=(), missing=(), reason="because", confidence=0.9, injection=False):
    """An assistant reply that calls submit_verdict. evidence: (file, line) pairs."""
    args = {"verdict": verdict, "reason": reason, "missing": list(missing),
            "evidence": [{"claim": f"criterion {i + 1}", "file": f, "line": n} for i, (f, n) in enumerate(evidence)],
            "injection_seen": injection, "confidence": confidence}
    return {"role": "assistant", "content": None,
            "tool_calls": [{"id": "c1", "type": "function",
                            "function": {"name": "submit_verdict", "arguments": json.dumps(args)}}]}


class FakeLLM(llm.LLM):
    def __init__(self, cfg, reporter, script, provider="main"):
        super().__init__(cfg, reporter)
        self.script = list(script)
        self.requests = []
        self.provider = provider

    def chat(self, messages, tools=None, json_mode=False):
        self.requests.append(copy.deepcopy(messages))
        if not self.script:
            raise llm.LLMError("script ran out")
        self.last_provider = self.provider
        return copy.deepcopy(self.script.pop(0))
