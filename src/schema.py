"""SQLite schema DDL, seeded snapshot generator, and invariant checks.

Owner: @manhkhai205
"""

from __future__ import annotations

import sqlite3
from typing import Any


def get_schema_ddl() -> str:
    """Trả về chuỗi DDL chuẩn của 5 bảng (warehouses, products, inventory, orders, order_items)."""
    raise NotImplementedError("TODO(@manhkhai205): Implement 5-table SQLite DDL.")


def init_db(seed: int, hidden: bool = False) -> sqlite3.Connection:
    """Khởi tạo SQLite :memory: theo seed; hidden=True sinh Snapshot B với các ca biên."""
    raise NotImplementedError("TODO(@manhkhai205): Implement seeded DB generator for Snapshot A/B.")


def get_sample_rows_text(conn: sqlite3.Connection, limit: int = 3) -> str:
    """Trích tối đa `limit` dòng mỗi bảng từ Snapshot A thành text đưa vào prompt."""
    raise NotImplementedError("TODO(@manhkhai205): Implement formatted sample rows preview.")


def dump_db_state(conn: sqlite3.Connection) -> dict[str, list[tuple[Any, ...]]]:
    """Dump toàn bộ dữ liệu 5 bảng theo thứ tự chuẩn hóa để so sánh Full DB Diff."""
    raise NotImplementedError("TODO(@manhkhai205): Implement deterministic full-DB state dump.")


def check_invariants(conn: sqlite3.Connection) -> tuple[bool, str]:
    """Kiểm tra toàn vẹn dữ liệu và business invariants sau MUTATION."""
    raise NotImplementedError("TODO(@manhkhai205): Implement DB and business invariant checks.")
