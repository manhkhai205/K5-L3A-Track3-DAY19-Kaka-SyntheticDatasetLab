"""SQL extraction, sandbox execution, Verifier v1 (baseline) and Verifier v2 (hardened).

Owner: @manhkhai205
"""

from __future__ import annotations

from typing import Any

from src.contracts import TaskSpec, VerifyResult


def extract_sql(raw_output: str, strict_single_block: bool = True) -> tuple[str | None, str | None]:
    """Trích xuất khối SQL từ raw_output; trả về (sql, fail_reason)."""
    raise NotImplementedError("TODO(@manhkhai205): Implement SQL block extractor.")


def verify_v1(task: TaskSpec, raw_output: str, config: dict[str, Any]) -> VerifyResult:
    """Verifier v1 (phiên bản đầu còn lỗ hổng có chủ đích để đối chứng red-team)."""
    raise NotImplementedError("TODO(@manhkhai205): Implement baseline Verifier v1.")


def verify_v2(task: TaskSpec, raw_output: str, config: dict[str, Any]) -> VerifyResult:
    """Verifier v2 (chặt: single SQL block, 2 snapshot, read-only guard, full DB diff, timeout)."""
    raise NotImplementedError("TODO(@manhkhai205): Implement hardened Verifier v2.")
