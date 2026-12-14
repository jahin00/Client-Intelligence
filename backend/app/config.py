"""Central configuration, read from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    base_dir: Path = Path(__file__).resolve().parent.parent
    data_dir: Path = field(default_factory=lambda: Path(_env("CIP_DATA_DIR", str(Path(__file__).resolve().parent.parent / "data"))))
    database_url: str = _env("CIP_DATABASE_URL", "")
    # LLM provider: "mock" (deterministic, no keys, default), "ollama" (local model).
    llm_provider: str = _env("CIP_LLM_PROVIDER", "mock")
    ollama_url: str = _env("CIP_OLLAMA_URL", "http://localhost:11434")
    ollama_model: str = _env("CIP_OLLAMA_MODEL", "llama3.1:8b")
    # Research: "fixture" (offline, uses bundled sample data) or "web" (live fetch of URLs).
    research_mode: str = _env("CIP_RESEARCH_MODE", "fixture")
    max_upload_mb: int = int(_env("CIP_MAX_UPLOAD_MB", "50"))
    # Per-project AI usage cap (tokens). Protects against runaway model spend.
    token_budget_per_project: int = int(_env("CIP_TOKEN_BUDGET", "200000"))

    @property
    def sqlalchemy_url(self) -> str:
        if self.database_url:
            return self.database_url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{self.data_dir / 'platform.db'}"


settings = Settings()
