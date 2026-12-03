"""OpenRouter API rollout generator with retry/backoff, pilot/main presets, and mock mode.

Owner: @ducanh005
"""

from __future__ import annotations

from typing import Any

from src.contracts import RolloutRecord, TaskSpec


def list_free_models(api_key: str, base_url: str = "https://openrouter.ai/api/v1") -> list[str]:
    """Truy vấn endpoint /models của OpenRouter và trả về danh sách model `:free` khả dụng."""
    raise NotImplementedError("TODO(@ducanh005): Implement OpenRouter free models lookup.")


def call_openrouter(prompt: str, config: dict[str, Any], model: str) -> tuple[str, float]:
    """Gọi OpenRouter chat completions với retry/backoff; trả về (raw_output, latency_sec)."""
    raise NotImplementedError("TODO(@ducanh005): Implement OpenRouter API client call.")


def run_generation(
    tasks: list[TaskSpec],
    config: dict[str, Any],
    mode: str = "pilot",
    mock: bool = False,
) -> list[RolloutRecord]:
    """Chạy sinh rollouts, chấm qua verifier active và ghi tuần tự từng dòng ra JSONL."""
    raise NotImplementedError("TODO(@ducanh005): Implement rollout generation and logging pipeline.")
