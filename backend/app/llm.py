"""LLM provider abstraction.

Two providers ship with the platform, matching the "no API keys" constraint:
  * mock   – deterministic, offline, default. Used for development, tests, and demos.
  * ollama – a local model served by Ollama (https://ollama.com). No keys needed.

Every consumer must tolerate an empty response: the rules engine produces a complete
result on its own, and the LLM only improves prose (summaries, narratives).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

import httpx

from .config import settings

log = logging.getLogger(__name__)


@dataclass
class LLMResult:
    text: str
    tokens: int


class LLMProvider:
    name = "base"

    def complete(self, system: str, prompt: str, *, max_tokens: int = 600) -> LLMResult:  # pragma: no cover
        raise NotImplementedError


class MockProvider(LLMProvider):
    """Returns no generated prose. Callers fall back to template text from the rules engine."""

    name = "mock"

    def complete(self, system: str, prompt: str, *, max_tokens: int = 600) -> LLMResult:
        return LLMResult(text="", tokens=0)


class OllamaProvider(LLMProvider):
    name = "ollama"

    def __init__(self, base_url: str, model: str, timeout: float = 120.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    def complete(self, system: str, prompt: str, *, max_tokens: int = 600) -> LLMResult:
        payload = {
            "model": self.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "options": {"num_predict": max_tokens, "temperature": 0.2},
        }
        try:
            r = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=self.timeout)
            r.raise_for_status()
            data = r.json()
        except (httpx.HTTPError, ValueError) as exc:
            # Never fail a pipeline because the local model is down; the rules output stands.
            log.warning("ollama unavailable, falling back to templates: %s", exc)
            return LLMResult(text="", tokens=0)
        text = data.get("message", {}).get("content", "").strip()
        tokens = int(data.get("prompt_eval_count", 0)) + int(data.get("eval_count", 0))
        return LLMResult(text=text, tokens=tokens)


def get_provider() -> LLMProvider:
    if settings.llm_provider == "ollama":
        return OllamaProvider(settings.ollama_url, settings.ollama_model)
    return MockProvider()
