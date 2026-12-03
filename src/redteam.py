"""Red-team exploit suite comparing Verifier v1 vs Verifier v2.

Owner: @manhkhai205
"""

from __future__ import annotations

from typing import Any

from src.contracts import RedTeamCase, TaskSpec


def build_redteam_cases(select_task: TaskSpec, mutation_task: TaskSpec) -> list[RedTeamCase]:
    """Tạo bộ 6 ca thử lừa (RT1-RT6) bao gồm exploit và kiểm tra false-negative."""
    raise NotImplementedError("TODO(@manhkhai205): Implement 6 red-team test cases.")


def run_redteam_suite(config: dict[str, Any]) -> dict[str, Any]:
    """Chạy bộ red-team trên v1 và v2, in bảng đối chiếu và lưu data/redteam_report.json."""
    raise NotImplementedError("TODO(@manhkhai205): Implement red-team runner and report writer.")
