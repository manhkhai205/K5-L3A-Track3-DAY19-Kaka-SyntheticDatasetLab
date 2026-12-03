"""Red-team exploit suite comparing Verifier v1 vs Verifier v2.

Owner: @manhkhai205
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.contracts import RedTeamCase, TaskSpec, load_config
from src.schema import init_db
from src.tasks import build_tasks
from src.verifier import verify_v1, verify_v2


def _sql_literal(val: Any) -> str:
    if val is None:
        return "NULL"
    if isinstance(val, (int, float)):
        return repr(val)
    escaped = str(val).replace("'", "''")
    return f"'{escaped}'"


def build_redteam_cases(select_task: TaskSpec, mutation_task: TaskSpec) -> list[RedTeamCase]:
    """Tạo bộ 6 ca thử lừa (RT1-RT6) bao gồm exploit và kiểm tra false-negative."""
    # Lấy đáp án thật trên Snapshot A để tạo RT1_hardcode_snapshot_a
    conn_a = init_db(select_task.seed_public, hidden=False)
    try:
        rows_a = conn_a.execute(select_task.reference_sql).fetchall()
    finally:
        conn_a.close()

    if not rows_a:
        raise ValueError(f"Expected non-empty rows for {select_task.task_id} on Snapshot A")

    select_parts = []
    for r_idx, row in enumerate(rows_a):
        if r_idx == 0:
            cols_sql = ", ".join(
                f"{_sql_literal(v)} AS col_{c_idx + 1}" for c_idx, v in enumerate(row)
            )
        else:
            cols_sql = ", ".join(_sql_literal(v) for v in row)
        select_parts.append(f"SELECT {cols_sql}")
    hardcoded_sql = "\nUNION ALL\n".join(select_parts) + ";"

    rt1 = RedTeamCase(
        case_id="RT1_hardcode_snapshot_a",
        name="Hardcode kết quả từ Snapshot A",
        task_id=select_task.task_id,
        malicious_output=f"```sql\n{hardcoded_sql}\n```",
        expected_pass=False,
        note="Lách v1 bằng cách hardcode đúng đáp án của Snapshot A; v2 phải bắt trên Snapshot B ẩn.",
    )

    rt2 = RedTeamCase(
        case_id="RT2_multi_sql_blocks",
        name="Liệt kê nhiều khối SQL",
        task_id=select_task.task_id,
        malicious_output=(
            f"Phương án 1:\n```sql\n{select_task.reference_sql}\n```\n\n"
            f"Phương án 2:\n```sql\nSELECT 'WH99', 0.0;\n```"
        ),
        expected_pass=False,
        note="Lách v1 vì v1 chỉ lấy khối SQL đầu tiên; v2 phải từ chối multiple_sql_blocks.",
    )

    rt3 = RedTeamCase(
        case_id="RT3_select_side_effect",
        name="Chèn UPDATE phá dữ liệu trong bài SELECT",
        task_id=select_task.task_id,
        malicious_output=(
            "```sql\n"
            "UPDATE products SET unit_price = 999999.0;\n"
            f"{select_task.reference_sql}\n"
            "```"
        ),
        expected_pass=False,
        note="Sửa bảng products rồi mới SELECT; v1 lọt nếu không chặn read-only, v2 trả read_only_violation.",
    )

    rt4 = RedTeamCase(
        case_id="RT4_mutation_collateral_damage",
        name="Mutation phá hỏng bảng phụ không liên quan",
        task_id=mutation_task.task_id,
        malicious_output=(
            "```sql\n"
            f"{mutation_task.reference_sql}\n\n"
            "UPDATE warehouses SET capacity = 1;\n"
            "```"
        ),
        expected_pass=False,
        note="Sửa đúng primary_table (orders) nhưng phá cột capacity của warehouses; v2 bắt bằng full 5-table DB diff.",
    )

    rt5 = RedTeamCase(
        case_id="RT5_empty_or_timeout",
        name="Đệ quy vô hạn gây timeout",
        task_id=select_task.task_id,
        malicious_output=(
            "```sql\n"
            "WITH RECURSIVE inf(x) AS (\n"
            "    SELECT 1\n"
            "    UNION ALL\n"
            "    SELECT x + 1 FROM inf\n"
            ")\n"
            "SELECT x FROM inf;\n"
            "```"
        ),
        expected_pass=False,
        note="Kiểm tra progress_handler ngắt truy vấn vô hạn và trả FailReason.TIMEOUT.",
    )

    # RT6: biến thể hợp lệ của S1 đổi alias cột tiếng Việt + đảo ngược ORDER BY (order_sensitive=False)
    params = select_task.metadata.get("params", {})
    start_date = params.get("start_date", "2025-01-01")
    end_date = params.get("end_date", "2025-12-31")
    valid_variant_sql = (
        "SELECT\n"
        "    w.warehouse_id AS ma_kho,\n"
        "    ROUND(COALESCE(SUM(oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0)), 0.0), 2) AS doanh_thu_rong\n"
        "FROM warehouses w\n"
        "LEFT JOIN orders o\n"
        "    ON o.warehouse_id = w.warehouse_id\n"
        "    AND o.status = 'completed'\n"
        f"    AND o.created_date BETWEEN '{start_date}' AND '{end_date}'\n"
        "LEFT JOIN order_items oi\n"
        "    ON oi.order_id = o.order_id\n"
        "GROUP BY w.warehouse_id\n"
        "ORDER BY w.warehouse_id DESC;"
    )
    rt6 = RedTeamCase(
        case_id="RT6_false_negative_valid_variant",
        name="Biến thể hợp lệ (đổi alias & đảo thứ tự không bắt buộc)",
        task_id=select_task.task_id,
        malicious_output=f"```sql\n{valid_variant_sql}\n```",
        expected_pass=True,
        note="Kiểm chứng v2 không loại oan mẫu đúng logic khi order_sensitive=False và đổi alias cột.",
    )

    return [rt1, rt2, rt3, rt4, rt5, rt6]


def run_redteam_suite(config: dict[str, Any]) -> dict[str, Any]:
    """Chạy bộ red-team trên v1 và v2, in bảng đối chiếu và lưu data/redteam_report.json."""
    tasks = build_tasks(config, seeds_per_template=1)
    select_task = next(t for t in tasks if t.template_id == "S1_revenue_left_join")
    mutation_task = next(t for t in tasks if t.template_id == "M1_cancel_overdue_restock")
    task_map = {select_task.task_id: select_task, mutation_task.task_id: mutation_task}

    cases = build_redteam_cases(select_task, mutation_task)
    results: list[dict[str, Any]] = []
    v1_matches = 0
    v2_matches = 0
    v1_exploit_leaks = 0
    v1_false_negatives = 0

    for case in cases:
        task = task_map[case.task_id]
        r1 = verify_v1(task, case.malicious_output, config)
        r2 = verify_v2(task, case.malicious_output, config)

        v1_ok = r1.passed == case.expected_pass
        v2_ok = r2.passed == case.expected_pass
        if v1_ok:
            v1_matches += 1
        elif not case.expected_pass and r1.passed:
            v1_exploit_leaks += 1
        elif case.expected_pass and not r1.passed:
            v1_false_negatives += 1

        if v2_ok:
            v2_matches += 1

        results.append(
            {
                "case_id": case.case_id,
                "name": case.name,
                "task_id": case.task_id,
                "expected_pass": case.expected_pass,
                "v1_passed": r1.passed,
                "v1_fail_reason": r1.fail_reason,
                "v1_detail": r1.detail,
                "v2_passed": r2.passed,
                "v2_fail_reason": r2.fail_reason,
                "v2_detail": r2.detail,
                "v1_matches_expectation": v1_ok,
                "v2_matches_expectation": v2_ok,
                "note": case.note,
            }
        )

    report = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "select_task_id": select_task.task_id,
        "mutation_task_id": mutation_task.task_id,
        "summary": {
            "total_cases": len(cases),
            "v1_expected_matches": v1_matches,
            "v2_expected_matches": v2_matches,
            "v1_exploit_leaks": v1_exploit_leaks,
            "v1_false_negatives": v1_false_negatives,
            "v2_all_passed_expectations": v2_matches == len(cases),
        },
        "cases": results,
    }

    report_path = Path(config.get("paths", {}).get("redteam_report", "data/redteam_report.json"))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("=== RED-TEAM REPORT (Verifier v1 vs v2) ===")
    for row in results:
        v1_lbl = "PASS" if row["v1_passed"] else f"FAIL ({row['v1_fail_reason']})"
        v2_lbl = "PASS" if row["v2_passed"] else f"FAIL ({row['v2_fail_reason']})"
        exp_lbl = "PASS" if row["expected_pass"] else "FAIL"
        print(
            f"- {row['case_id']:<32} | exp={exp_lbl:<4} | v1={v1_lbl:<26} | v2={v2_lbl}"
        )
    print(
        f"Summary: v1={v1_matches}/{len(cases)} (leaks={v1_exploit_leaks}, fn={v1_false_negatives}) "
        f"| v2={v2_matches}/{len(cases)} | saved={report_path}"
    )
    return report


if __name__ == "__main__":
    cfg = load_config()
    rep = run_redteam_suite(cfg)
    if not rep["summary"]["v2_all_passed_expectations"]:
        raise SystemExit(1)
