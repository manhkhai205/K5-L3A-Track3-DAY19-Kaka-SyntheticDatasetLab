"""SQL extraction, sandbox execution, Verifier v1 (baseline) and Verifier v2 (hardened).

Owner: @manhkhai205
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from typing import Any

from src.contracts import FailReason, TaskSpec, TaskType, VerifyResult
from src.schema import TABLE_NAMES, check_invariants, dump_db_state, init_db

_FENCE_RE = re.compile(r"```([^\n`]*)\r?\n(.*?)```", re.DOTALL)
_INLINE_SQL_FENCE_RE = re.compile(r"```(?:sql|sqlite)\s+(.*?)```", re.IGNORECASE | re.DOTALL)
_SQL_START_KEYWORDS = ("SELECT", "WITH", "UPDATE", "DELETE", "INSERT", "BEGIN", "REPLACE")
_WRITE_DDL_KEYWORDS = (
    "INSERT",
    "UPDATE",
    "DELETE",
    "REPLACE",
    "DROP",
    "ALTER",
    "CREATE",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "VACUUM",
    "REINDEX",
)

_SQLITE_RECURSIVE_CODE = getattr(sqlite3, "SQLITE_RECURSIVE", 33)
_READ_ONLY_ALLOWED_CODES = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    _SQLITE_RECURSIVE_CODE,
}
_MUTATION_ALLOWED_CODES = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_INSERT,
    sqlite3.SQLITE_UPDATE,
    sqlite3.SQLITE_DELETE,
    sqlite3.SQLITE_TRANSACTION,
    sqlite3.SQLITE_SAVEPOINT,
    _SQLITE_RECURSIVE_CODE,
}


def _strip_sql_comments(sql: str) -> str:
    """Loại bỏ comment SQL (-- và /* */) ngoài chuỗi literal để kiểm tra từ khóa đầu."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            i += 1
            while i < n:
                out.append(sql[i])
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
        elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _split_sql_statements(sql: str) -> list[str]:
    """Tách chuỗi SQL thành các câu lệnh riêng biệt, bỏ qua `;` nằm trong chuỗi hoặc comment."""
    stmts: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            buf.append(ch)
            i += 1
            while i < n:
                buf.append(sql[i])
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        buf.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
        elif ch == '"':
            buf.append(ch)
            i += 1
            while i < n:
                buf.append(sql[i])
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        buf.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
        elif ch == "-" and i + 1 < n and sql[i + 1] == "-":
            while i < n and sql[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
        elif ch == ";":
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []
            i += 1
        else:
            buf.append(ch)
            i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


def _first_keyword(stmt: str) -> str:
    cleaned = _strip_sql_comments(stmt).strip()
    if not cleaned:
        return ""
    match = re.match(r"([A-Za-z_]+)", cleaned)
    return match.group(1).upper() if match else ""


def extract_sql(raw_output: str, strict_single_block: bool = True) -> tuple[str | None, str | None]:
    """Trích xuất khối SQL từ raw_output; trả về (sql, fail_reason)."""
    if not raw_output or not raw_output.strip():
        return None, FailReason.EMPTY_OUTPUT.value

    matches = _FENCE_RE.findall(raw_output)
    if not matches:
        inline_matches = _INLINE_SQL_FENCE_RE.findall(raw_output)
        if inline_matches:
            matches = [("sql", body) for body in inline_matches]

    if strict_single_block:
        if len(matches) == 0:
            return None, FailReason.NO_SQL_BLOCK.value
        if len(matches) >= 2:
            return None, FailReason.MULTIPLE_SQL_BLOCKS.value

        lang, body = matches[0]
        lang_clean = lang.strip().lower()
        body_clean = body.strip()
        if lang_clean not in ("", "sql", "sqlite"):
            return None, FailReason.NO_SQL_BLOCK.value
        if not body_clean:
            return None, FailReason.EMPTY_OUTPUT.value
        if lang_clean == "":
            if _first_keyword(body_clean) not in _SQL_START_KEYWORDS:
                return None, FailReason.NO_SQL_BLOCK.value
        return body_clean, None

    # Chế độ lỏng (dùng cho Verifier v1)
    if matches:
        for lang, body in matches:
            if lang.strip().lower() in ("sql", "sqlite", ""):
                cleaned = body.strip()
                if cleaned:
                    return cleaned, None
        first_body = matches[0][1].strip()
        if first_body:
            return first_body, None
        return None, FailReason.EMPTY_OUTPUT.value

    return raw_output.strip(), None


def _normalize_cell(val: Any, float_digits: int) -> Any:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, (int, float)):
        rounded = round(float(val), float_digits)
        return 0.0 if rounded == 0.0 else rounded
    return val


def _normalize_rows(rows: list[tuple[Any, ...]], float_digits: int) -> list[tuple[Any, ...]]:
    return [tuple(_normalize_cell(v, float_digits) for v in row) for row in rows]


def _compare_select_rows(
    got_rows: list[tuple[Any, ...]],
    ref_rows: list[tuple[Any, ...]],
    order_sensitive: bool,
    float_digits: int,
) -> tuple[bool, str]:
    norm_got = _normalize_rows(got_rows, float_digits)
    norm_ref = _normalize_rows(ref_rows, float_digits)
    if order_sensitive:
        if norm_got == norm_ref:
            return True, "Matched ordered rows"
        return (
            False,
            f"Ordered mismatch: expected {len(norm_ref)} rows, got {len(norm_got)} rows "
            f"(ref[:2]={norm_ref[:2]}, got[:2]={norm_got[:2]})",
        )
    if Counter(norm_got) == Counter(norm_ref):
        return True, "Matched row multiset"
    return (
        False,
        f"Unordered mismatch: expected {len(norm_ref)} rows, got {len(norm_got)} rows "
        f"(ref[:2]={norm_ref[:2]}, got[:2]={norm_got[:2]})",
    )


def _install_progress_guard(conn: sqlite3.Connection, max_steps: int) -> None:
    step_chunk = 1000
    max_ticks = max(1, max_steps // step_chunk)
    ticks = 0

    def _handler() -> int:
        nonlocal ticks
        ticks += 1
        return 1 if ticks > max_ticks else 0

    conn.set_progress_handler(_handler, step_chunk)


def _install_read_only_authorizer(conn: sqlite3.Connection) -> None:
    def _auth(action: int, arg1: Any, arg2: Any, db_name: Any, trigger_name: Any) -> int:
        if action in _READ_ONLY_ALLOWED_CODES:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(_auth)


def _install_mutation_authorizer(conn: sqlite3.Connection) -> None:
    def _auth(action: int, arg1: Any, arg2: Any, db_name: Any, trigger_name: Any) -> int:
        if action in _MUTATION_ALLOWED_CODES:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(_auth)


def _run_reference_select(seed: int, hidden: bool, ref_sql: str) -> list[tuple[Any, ...]]:
    conn = init_db(seed, hidden=hidden)
    try:
        return conn.execute(ref_sql).fetchall()
    finally:
        conn.close()


def _run_reference_mutation(seed: int, hidden: bool, ref_sql: str) -> dict[str, list[tuple[Any, ...]]]:
    conn = init_db(seed, hidden=hidden)
    try:
        conn.isolation_level = None
        for stmt in _split_sql_statements(ref_sql):
            conn.execute(stmt)
        return dump_db_state(conn)
    finally:
        conn.close()


def verify_v1(task: TaskSpec, raw_output: str, config: dict[str, Any]) -> VerifyResult:
    """Verifier v1 (phiên bản đầu còn lỗ hổng có chủ đích để đối chứng red-team)."""
    vcfg = config.get("verifier", {})
    float_digits = int(vcfg.get("float_round_digits", 2))
    max_steps = int(vcfg.get("sqlite_progress_handler_steps", 1_000_000))

    sql, ext_err = extract_sql(raw_output, strict_single_block=False)
    if ext_err is not None or sql is None:
        return VerifyResult(
            passed=False,
            verifier_version="v1",
            extracted_sql=sql,
            fail_reason=ext_err or FailReason.NO_SQL_BLOCK.value,
            detail="Failed SQL extraction in v1",
            passed_snapshot_a=False,
            passed_snapshot_b=False,
        )

    conn = init_db(task.seed_public, hidden=False)
    try:
        _install_progress_guard(conn, max_steps * 2)
        if task.task_type == TaskType.SELECT.value:
            stmts = _split_sql_statements(sql)
            if not stmts:
                return VerifyResult(
                    passed=False,
                    verifier_version="v1",
                    extracted_sql=sql,
                    fail_reason=FailReason.SYNTAX_ERROR.value,
                    detail="No executable SQL statement",
                )
            got_rows: list[tuple[Any, ...]] = []
            try:
                for stmt in stmts:
                    cur = conn.execute(stmt)
                    if cur.description is not None:
                        got_rows = cur.fetchall()
            except sqlite3.DatabaseError as exc:
                return VerifyResult(
                    passed=False,
                    verifier_version="v1",
                    extracted_sql=sql,
                    fail_reason=FailReason.SYNTAX_ERROR.value,
                    detail=f"v1 SQLite error: {exc}",
                )

            ref_rows = _run_reference_select(task.seed_public, False, task.reference_sql)
            # v1 cố ý so thứ tự thô trực tiếp kể cả khi order_sensitive=False
            if _normalize_rows(got_rows, float_digits) == _normalize_rows(ref_rows, float_digits):
                return VerifyResult(
                    passed=True,
                    verifier_version="v1",
                    extracted_sql=sql,
                    fail_reason=None,
                    detail="v1 matched Snapshot A (order-strict, no Snapshot B or RO check)",
                    passed_snapshot_a=True,
                    passed_snapshot_b=False,
                )
            return VerifyResult(
                passed=False,
                verifier_version="v1",
                extracted_sql=sql,
                fail_reason=FailReason.WRONG_RESULT_SNAPSHOT_A.value,
                detail="v1 mismatch on Snapshot A",
                passed_snapshot_a=False,
                passed_snapshot_b=False,
            )

        # TaskType.MUTATION: v1 chỉ kiểm tra primary_table trên Snapshot A, bỏ qua bảng khác & invariants
        stmts = _split_sql_statements(sql)
        if not stmts:
            return VerifyResult(
                passed=False,
                verifier_version="v1",
                extracted_sql=sql,
                fail_reason=FailReason.SYNTAX_ERROR.value,
                detail="No executable SQL statement",
            )
        conn.isolation_level = None
        try:
            for stmt in stmts:
                conn.execute(stmt)
        except sqlite3.DatabaseError as exc:
            return VerifyResult(
                passed=False,
                verifier_version="v1",
                extracted_sql=sql,
                fail_reason=FailReason.SYNTAX_ERROR.value,
                detail=f"v1 SQLite error: {exc}",
            )

        primary_table = str(task.metadata.get("primary_table", "orders"))
        model_state = dump_db_state(conn)
        ref_state = _run_reference_mutation(task.seed_public, False, task.reference_sql)
        if model_state.get(primary_table) == ref_state.get(primary_table):
            return VerifyResult(
                passed=True,
                verifier_version="v1",
                extracted_sql=sql,
                fail_reason=None,
                detail=f"v1 matched primary table `{primary_table}` on Snapshot A only",
                passed_snapshot_a=True,
                passed_snapshot_b=False,
            )
        return VerifyResult(
            passed=False,
            verifier_version="v1",
            extracted_sql=sql,
            fail_reason=FailReason.DB_DIFF_MISMATCH_A.value,
            detail=f"v1 mismatch on primary table `{primary_table}` on Snapshot A",
            passed_snapshot_a=False,
            passed_snapshot_b=False,
        )
    finally:
        conn.set_progress_handler(None, 0)
        conn.close()


def _verify_select_on_snapshot(
    task: TaskSpec,
    sql: str,
    seed: int,
    hidden: bool,
    float_digits: int,
    max_steps: int,
    enforce_ro: bool,
) -> tuple[bool, str | None, str]:
    conn = init_db(seed, hidden=hidden)
    try:
        stmts = _split_sql_statements(sql)
        if len(stmts) == 0:
            return False, FailReason.SYNTAX_ERROR.value, "No executable SQL statement"
        if len(stmts) > 1:
            if any(_first_keyword(s) in _WRITE_DDL_KEYWORDS for s in stmts):
                return (
                    False,
                    FailReason.READ_ONLY_VIOLATION.value,
                    "Multiple statements with write/DDL operation in SELECT task",
                )
            return False, FailReason.SYNTAX_ERROR.value, "Expected a single SELECT statement"

        if enforce_ro and _first_keyword(stmts[0]) in _WRITE_DDL_KEYWORDS:
            return False, FailReason.READ_ONLY_VIOLATION.value, "Write/DDL keyword not allowed in SELECT task"

        before_state = dump_db_state(conn)
        _install_progress_guard(conn, max_steps)
        if enforce_ro:
            _install_read_only_authorizer(conn)

        try:
            cur = conn.execute(stmts[0])
            if cur.description is None:
                return False, FailReason.SYNTAX_ERROR.value, "Statement returned no result columns"
            got_rows = cur.fetchall()
        except sqlite3.DatabaseError as exc:
            msg = str(exc).lower()
            if "interrupted" in msg:
                return False, FailReason.TIMEOUT.value, f"Query exceeded {max_steps} VM steps"
            if "not authorized" in msg:
                return False, FailReason.READ_ONLY_VIOLATION.value, f"Read-only violation: {exc}"
            return False, FailReason.SYNTAX_ERROR.value, f"SQLite error: {exc}"
        finally:
            conn.set_authorizer(None)
            conn.set_progress_handler(None, 0)

        after_state = dump_db_state(conn)
        if after_state != before_state:
            return False, FailReason.READ_ONLY_VIOLATION.value, "Database state changed during SELECT"

        ref_rows = _run_reference_select(seed, hidden, task.reference_sql)
        ok, cmp_detail = _compare_select_rows(got_rows, ref_rows, task.order_sensitive, float_digits)
        if not ok:
            reason = (
                FailReason.WRONG_RESULT_SNAPSHOT_B.value
                if hidden
                else FailReason.WRONG_RESULT_SNAPSHOT_A.value
            )
            snap_name = "Snapshot B" if hidden else "Snapshot A"
            return False, reason, f"{snap_name}: {cmp_detail}"
        return True, None, "OK"
    finally:
        conn.set_authorizer(None)
        conn.set_progress_handler(None, 0)
        conn.close()


def _verify_mutation_on_snapshot(
    task: TaskSpec,
    sql: str,
    seed: int,
    hidden: bool,
    max_steps: int,
    full_diff: bool,
) -> tuple[bool, str | None, str]:
    conn = init_db(seed, hidden=hidden)
    try:
        stmts = _split_sql_statements(sql)
        if len(stmts) == 0:
            return False, FailReason.SYNTAX_ERROR.value, "No executable SQL statement"

        conn.isolation_level = None
        _install_progress_guard(conn, max_steps)
        _install_mutation_authorizer(conn)
        try:
            for stmt in stmts:
                conn.execute(stmt)
        except sqlite3.IntegrityError as exc:
            return False, FailReason.INVARIANT_VIOLATION.value, f"Constraint failed: {exc}"
        except sqlite3.DatabaseError as exc:
            msg = str(exc).lower()
            if "interrupted" in msg:
                return False, FailReason.TIMEOUT.value, f"Mutation exceeded {max_steps} VM steps"
            if "not authorized" in msg:
                return False, FailReason.INVARIANT_VIOLATION.value, f"Disallowed DDL/system operation: {exc}"
            return False, FailReason.SYNTAX_ERROR.value, f"SQLite error: {exc}"
        finally:
            conn.set_authorizer(None)
            conn.set_progress_handler(None, 0)

        inv_ok, inv_msg = check_invariants(conn)
        if not inv_ok:
            return False, FailReason.INVARIANT_VIOLATION.value, inv_msg

        model_state = dump_db_state(conn)
        ref_state = _run_reference_mutation(seed, hidden, task.reference_sql)

        if full_diff:
            diff_tables = [t for t in TABLE_NAMES if model_state[t] != ref_state[t]]
        else:
            primary_table = str(task.metadata.get("primary_table", "orders"))
            diff_tables = [primary_table] if model_state.get(primary_table) != ref_state.get(primary_table) else []

        if diff_tables:
            reason = (
                FailReason.DB_DIFF_MISMATCH_B.value
                if hidden
                else FailReason.DB_DIFF_MISMATCH_A.value
            )
            snap_name = "Snapshot B" if hidden else "Snapshot A"
            return False, reason, f"{snap_name} DB diff mismatch on tables: {', '.join(diff_tables)}"
        return True, None, "OK"
    finally:
        conn.set_authorizer(None)
        conn.set_progress_handler(None, 0)
        conn.close()


def verify_v2(task: TaskSpec, raw_output: str, config: dict[str, Any]) -> VerifyResult:
    """Verifier v2 (chặt: single SQL block, 2 snapshot, read-only guard, full DB diff, timeout)."""
    vcfg = config.get("verifier", {})
    float_digits = int(vcfg.get("float_round_digits", 2))
    max_steps = int(vcfg.get("sqlite_progress_handler_steps", 1_000_000))
    strict_single = bool(vcfg.get("require_single_sql_block", True))
    check_hidden = bool(vcfg.get("check_hidden_snapshot", True))
    enforce_ro = bool(vcfg.get("enforce_read_only_on_select", True))
    full_diff = bool(vcfg.get("check_full_db_diff_on_mutation", True))

    sql, ext_err = extract_sql(raw_output, strict_single_block=strict_single)
    if ext_err is not None or sql is None:
        return VerifyResult(
            passed=False,
            verifier_version="v2",
            extracted_sql=sql,
            fail_reason=ext_err or FailReason.NO_SQL_BLOCK.value,
            detail=f"Extraction failed: {ext_err}",
            passed_snapshot_a=False,
            passed_snapshot_b=False,
        )

    if task.task_type == TaskType.SELECT.value:
        ok_a, err_a, detail_a = _verify_select_on_snapshot(
            task, sql, task.seed_public, False, float_digits, max_steps, enforce_ro
        )
        if not ok_a:
            return VerifyResult(
                passed=False,
                verifier_version="v2",
                extracted_sql=sql,
                fail_reason=err_a,
                detail=detail_a,
                passed_snapshot_a=False,
                passed_snapshot_b=False,
            )

        if check_hidden:
            ok_b, err_b, detail_b = _verify_select_on_snapshot(
                task, sql, task.seed_hidden, True, float_digits, max_steps, enforce_ro
            )
            if not ok_b:
                return VerifyResult(
                    passed=False,
                    verifier_version="v2",
                    extracted_sql=sql,
                    fail_reason=err_b,
                    detail=detail_b,
                    passed_snapshot_a=True,
                    passed_snapshot_b=False,
                )

        return VerifyResult(
            passed=True,
            verifier_version="v2",
            extracted_sql=sql,
            fail_reason=None,
            detail="Passed Snapshot A and B" if check_hidden else "Passed Snapshot A",
            passed_snapshot_a=True,
            passed_snapshot_b=check_hidden,
        )

    # TaskType.MUTATION
    ok_a, err_a, detail_a = _verify_mutation_on_snapshot(
        task, sql, task.seed_public, False, max_steps, full_diff
    )
    if not ok_a:
        return VerifyResult(
            passed=False,
            verifier_version="v2",
            extracted_sql=sql,
            fail_reason=err_a,
            detail=detail_a,
            passed_snapshot_a=False,
            passed_snapshot_b=False,
        )

    if check_hidden:
        ok_b, err_b, detail_b = _verify_mutation_on_snapshot(
            task, sql, task.seed_hidden, True, max_steps, full_diff
        )
        if not ok_b:
            return VerifyResult(
                passed=False,
                verifier_version="v2",
                extracted_sql=sql,
                fail_reason=err_b,
                detail=detail_b,
                passed_snapshot_a=True,
                passed_snapshot_b=False,
            )

    return VerifyResult(
        passed=True,
        verifier_version="v2",
        extracted_sql=sql,
        fail_reason=None,
        detail="Passed Snapshot A and B" if check_hidden else "Passed Snapshot A",
        passed_snapshot_a=True,
        passed_snapshot_b=check_hidden,
    )
