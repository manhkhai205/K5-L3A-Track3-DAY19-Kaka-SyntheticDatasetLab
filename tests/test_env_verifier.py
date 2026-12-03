"""Unit & integration tests for schema, tasks, verifier, and redteam (@manhkhai205)."""

from __future__ import annotations

import sqlite3

from src.contracts import FailReason, load_config
from src.redteam import run_redteam_suite
from src.schema import (
    TABLE_NAMES,
    check_invariants,
    dump_db_state,
    get_sample_rows_text,
    init_db,
)
from src.tasks import build_tasks, verify_all_references
from src.verifier import extract_sql, verify_v2


def test_schema_determinism_and_snapshots() -> None:
    conn_a1 = init_db(1900, hidden=False)
    conn_a2 = init_db(1900, hidden=False)
    conn_b = init_db(11900, hidden=True)
    try:
        state_a1 = dump_db_state(conn_a1)
        state_a2 = dump_db_state(conn_a2)
        state_b = dump_db_state(conn_b)

        assert tuple(state_a1.keys()) == TABLE_NAMES
        assert state_a1 == state_a2
        assert state_a1 != state_b

        ok, msg = check_invariants(conn_a1)
        assert ok, msg
        ok_b, msg_b = check_invariants(conn_b)
        assert ok_b, msg_b

        sample_text = get_sample_rows_text(conn_a1, limit=3)
        for tbl in TABLE_NAMES:
            assert f"Bảng `{tbl}`" in sample_text
    finally:
        conn_a1.close()
        conn_a2.close()
        conn_b.close()


def test_check_invariants_detects_schema_and_domain_violations() -> None:
    # 1. Missing table detection
    conn = init_db(1900, hidden=False)
    try:
        conn.execute("DROP TABLE order_items")
        ok, msg = check_invariants(conn)
        assert not ok
        assert "order_items" in msg
    finally:
        conn.close()

    # 2. Domain violation without SQLite CHECK (simulate corrupted/relaxed schema)
    raw = sqlite3.connect(":memory:")
    try:
        raw.executescript(
            """
            CREATE TABLE warehouses (warehouse_id TEXT PRIMARY KEY, city TEXT, capacity INTEGER);
            CREATE TABLE products (product_id TEXT PRIMARY KEY, name TEXT, category TEXT, unit_price REAL, is_active INTEGER);
            CREATE TABLE inventory (warehouse_id TEXT, product_id TEXT, stock_qty INTEGER);
            CREATE TABLE orders (order_id TEXT PRIMARY KEY, customer_id TEXT, warehouse_id TEXT, status TEXT, created_date TEXT, shipped_date TEXT, discount_pct REAL);
            CREATE TABLE order_items (order_id TEXT, product_id TEXT, qty INTEGER, unit_price_at_order REAL);
            INSERT INTO warehouses VALUES ('WH01', 'Hanoi', 100);
            INSERT INTO products VALUES ('P001', 'Item', 'Home', 10.0, 1);
            INSERT INTO inventory VALUES ('WH01', 'P001', -3);
            INSERT INTO orders VALUES ('O1', 'C1', 'WH01', 'pending', '2025-01-01', NULL, 120.0);
            """
        )
        ok, msg = check_invariants(raw)
        assert not ok
        assert "stock_qty < 0" in msg
    finally:
        raw.close()


def test_build_tasks_and_verify_all_references() -> None:
    cfg = load_config("configs/experiment.json")
    pilot_tasks = build_tasks(cfg, seeds_per_template=1)
    main_tasks = build_tasks(cfg, seeds_per_template=3)

    assert len(pilot_tasks) == 9
    assert len(main_tasks) == 27
    assert verify_all_references(main_tasks, cfg) is True


def test_sql_traps_actually_discriminate() -> None:
    cfg = load_config("configs/experiment.json")
    tasks = {t.template_id: t for t in build_tasks(cfg, seeds_per_template=1)}

    # S1: INNER JOIN drops zero-revenue warehouse -> FAIL
    s1_bad = """```sql
    SELECT w.warehouse_id, ROUND(SUM(oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0)), 2)
    FROM warehouses w
    JOIN orders o ON o.warehouse_id = w.warehouse_id AND o.status = 'completed'
    JOIN order_items oi ON oi.order_id = o.order_id
    GROUP BY w.warehouse_id;
    ```"""
    assert verify_v2(tasks["S1_revenue_left_join"], s1_bad, cfg).passed is False

    # S2: ROW_NUMBER instead of DENSE_RANK drops tied rank-2 product -> FAIL
    s2_bad = """```sql
    WITH product_sales AS (
        SELECT p.category, p.product_id, SUM(oi.qty) AS total_qty
        FROM products p
        JOIN order_items oi ON oi.product_id = p.product_id
        JOIN orders o ON o.order_id = oi.order_id
        WHERE o.status = 'completed'
        GROUP BY p.category, p.product_id
    ),
    ranked AS (
        SELECT category, product_id, total_qty,
               ROW_NUMBER() OVER (PARTITION BY category ORDER BY total_qty DESC) AS qty_rank
        FROM product_sales
    )
    SELECT category, product_id, total_qty, qty_rank
    FROM ranked WHERE qty_rank <= 2
    ORDER BY category ASC, qty_rank ASC, product_id ASC;
    ```"""
    assert verify_v2(tasks["S2_top_k_category_window"], s2_bad, cfg).passed is False

    # M1: Cancelling orders BEFORE restocking inventory -> FAIL
    m1_bad_order = """```sql
    UPDATE orders SET status = 'cancelled' WHERE status = 'pending' AND created_date < '2025-04-01';
    UPDATE inventory SET stock_qty = stock_qty + 1 WHERE stock_qty < 0;
    ```"""
    assert verify_v2(tasks["M1_cancel_overdue_restock"], m1_bad_order, cfg).passed is False

    # M3: Ignoring warehouse_id in NOT EXISTS -> FAIL
    m3_bad = """```sql
    DELETE FROM inventory
    WHERE stock_qty = 0
      AND EXISTS (SELECT 1 FROM products p WHERE p.product_id = inventory.product_id AND p.is_active = 0)
      AND NOT EXISTS (
          SELECT 1 FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
          WHERE o.status = 'pending' AND oi.product_id = inventory.product_id
      );
    ```"""
    assert verify_v2(tasks["M3_prune_zero_stock_safe"], m3_bad, cfg).passed is False


def test_extract_sql_cases() -> None:
    assert extract_sql("") == (None, FailReason.EMPTY_OUTPUT.value)
    assert extract_sql("   \n\t ") == (None, FailReason.EMPTY_OUTPUT.value)
    assert extract_sql("SELECT 1;") == (None, FailReason.NO_SQL_BLOCK.value)
    assert extract_sql("```python\nprint(1)\n```") == (None, FailReason.NO_SQL_BLOCK.value)
    assert extract_sql("```\njust some text\n```") == (None, FailReason.NO_SQL_BLOCK.value)
    assert extract_sql("```sql\n   \n```") == (None, FailReason.EMPTY_OUTPUT.value)

    sql_u, err_u = extract_sql("```SQL\nSELECT 1;\n```", strict_single_block=True)
    assert err_u is None and sql_u == "SELECT 1;"

    sql_plain, err_plain = extract_sql("```\n-- comment\nSELECT 1;\n```", strict_single_block=True)
    assert err_plain is None and sql_plain == "-- comment\nSELECT 1;"

    assert extract_sql("```sql\nSELECT 1;\n```\n```sql\nSELECT 2;\n```") == (
        None,
        FailReason.MULTIPLE_SQL_BLOCKS.value,
    )


def test_verify_v2_fail_reasons_and_tolerances() -> None:
    cfg = load_config("configs/experiment.json")
    tasks = {t.template_id: t for t in build_tasks(cfg, seeds_per_template=1)}
    s1 = tasks["S1_revenue_left_join"]
    s2 = tasks["S2_top_k_category_window"]
    m1 = tasks["M1_cancel_overdue_restock"]
    m2 = tasks["M2_discount_unsold_category"]

    assert verify_v2(s1, "", cfg).fail_reason == FailReason.EMPTY_OUTPUT.value
    assert verify_v2(s1, "SELECT 1;", cfg).fail_reason == FailReason.NO_SQL_BLOCK.value
    assert (
        verify_v2(s1, f"```sql\n{s1.reference_sql}\n```\n```sql\nSELECT 1;\n```", cfg).fail_reason
        == FailReason.MULTIPLE_SQL_BLOCKS.value
    )
    assert verify_v2(s1, "```sql\nSELEC * FROM missing_tbl;\n```", cfg).fail_reason == FailReason.SYNTAX_ERROR.value
    assert (
        verify_v2(
            s1,
            "```sql\nWITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM c) SELECT n FROM c;\n```",
            cfg,
        ).fail_reason
        == FailReason.TIMEOUT.value
    )
    assert (
        verify_v2(s1, f"```sql\nDELETE FROM order_items;\n{s1.reference_sql}\n```", cfg).fail_reason
        == FailReason.READ_ONLY_VIOLATION.value
    )
    assert verify_v2(s1, "```sql\nDELETE FROM warehouses;\n```", cfg).fail_reason == FailReason.READ_ONLY_VIOLATION.value
    assert verify_v2(s1, "```sql\nSELECT warehouse_id, 0.0 FROM warehouses;\n```", cfg).fail_reason == FailReason.WRONG_RESULT_SNAPSHOT_A.value

    # Float vs int equivalence (COALESCE(..., 0) returns integer 0 instead of 0.0)
    s1_int_zero = f"""```sql
    SELECT w.warehouse_id, COALESCE(ROUND(SUM(oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0)), 2), 0)
    FROM warehouses w
    LEFT JOIN orders o ON o.warehouse_id = w.warehouse_id AND o.status = 'completed'
        AND o.created_date BETWEEN '{s1.metadata["params"]["start_date"]}' AND '{s1.metadata["params"]["end_date"]}'
    LEFT JOIN order_items oi ON oi.order_id = o.order_id
    GROUP BY w.warehouse_id;
    ```"""
    assert verify_v2(s1, s1_int_zero, cfg).passed is True

    # Order sensitive S2 rejects reversed order
    s2_wrong_order = s2.reference_sql.replace(
        "ORDER BY category ASC, qty_rank ASC, product_id ASC;",
        "ORDER BY category DESC, qty_rank ASC, product_id ASC;",
    )
    assert verify_v2(s2, f"```sql\n{s2_wrong_order}\n```", cfg).fail_reason == FailReason.WRONG_RESULT_SNAPSHOT_A.value

    # Mutation errors: invariant violation, mismatch A, mismatch B
    assert (
        verify_v2(m1, "```sql\nUPDATE inventory SET stock_qty = -5;\n```", cfg).fail_reason
        == FailReason.INVARIANT_VIOLATION.value
    )
    assert (
        verify_v2(m1, "```sql\nDROP TABLE order_items;\n```", cfg).fail_reason
        == FailReason.INVARIANT_VIOLATION.value
    )
    assert (
        verify_v2(m1, "```sql\nUPDATE orders SET status = 'cancelled' WHERE order_id = 'NONE';\n```", cfg).fail_reason
        == FailReason.DB_DIFF_MISMATCH_A.value
    )

    # DB_DIFF_MISMATCH_B: mutation matches Snapshot A exactly by hardcoding Snapshot A's affected product_ids,
    # while Snapshot B has a different set of unsold products (including P006/P024 or shifted prices).
    conn_a = init_db(m2.seed_public, hidden=False)
    try:
        cat = m2.metadata["params"]["category"]
        drop = m2.metadata["params"]["drop_pct"]
        pids_a = [
            r[0]
            for r in conn_a.execute(
                """SELECT product_id FROM products WHERE category = ? AND NOT EXISTS (
                       SELECT 1 FROM order_items oi JOIN orders o ON o.order_id = oi.order_id
                       WHERE oi.product_id = products.product_id AND o.status = 'completed'
                   )""",
                (cat,),
            ).fetchall()
        ]
    finally:
        conn_a.close()
    pid_list = ", ".join(f"'{p}'" for p in pids_a)
    m2_only_a = f"```sql\nUPDATE products SET unit_price = ROUND(unit_price * (1.0 - {drop} / 100.0), 2) WHERE product_id IN ({pid_list});\n```"
    res_b = verify_v2(m2, m2_only_a, cfg)
    assert res_b.passed is False
    assert res_b.passed_snapshot_a is True
    assert res_b.passed_snapshot_b is False
    assert res_b.fail_reason == FailReason.DB_DIFF_MISMATCH_B.value


def test_redteam_suite_passes_v2_expectations() -> None:
    cfg = load_config("configs/experiment.json")
    report = run_redteam_suite(cfg)
    summary = report["summary"]
    assert summary["total_cases"] == 6
    assert summary["v2_expected_matches"] == 6
    assert summary["v2_all_passed_expectations"] is True
    assert summary["v1_exploit_leaks"] >= 3
    assert summary["v1_false_negatives"] == 1
