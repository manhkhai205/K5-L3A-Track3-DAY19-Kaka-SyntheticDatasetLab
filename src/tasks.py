"""Parameterized task templates (5 SELECT + 4 MUTATION) and reference sanity check.

Owner: @manhkhai205
"""

from __future__ import annotations

from typing import Any

from src.contracts import TaskSpec


def build_tasks(config: dict[str, Any], seeds_per_template: int) -> list[TaskSpec]:
    """Sinh danh sách TaskSpec từ 9 template và các seed trong config."""
    raise NotImplementedError("TODO(@manhkhai205): Implement 9 parameterized SQL task templates.")


def verify_all_references(tasks: list[TaskSpec], config: dict[str, Any]) -> bool:
    """Chạy reference_sql của mọi task trên cả Snapshot A và B để chắc chắn 100% PASS."""
    raise NotImplementedError("TODO(@manhkhai205): Implement reference SQL sanity verification.")
