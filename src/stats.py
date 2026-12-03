"""SQL normalization/dedupe, SFT/DPO/rejected dataset builders, and reproducible stats.

Owner: @ducanh005
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def normalize_sql_for_dedupe(sql: str) -> str:
    """Chuẩn hóa câu SQL (bỏ comment, gom khoảng trắng, lowercase keyword) để dedupe."""
    raise NotImplementedError("TODO(@ducanh005): Implement SQL normalization for deduplication.")


def build_datasets_and_stats(raw_path: str | Path, config: dict[str, Any]) -> dict[str, Any]:
    """Đọc raw_rollouts.jsonl, xuất dataset_sft/dpo/rejected và trả về stats_summary."""
    raise NotImplementedError("TODO(@ducanh005): Implement dataset filtering and statistics summary.")
