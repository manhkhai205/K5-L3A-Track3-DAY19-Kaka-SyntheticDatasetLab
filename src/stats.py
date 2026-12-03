"""SQL normalization/dedupe, SFT/DPO/rejected dataset builders, and reproducible stats.

Owner: @ducanh005
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.contracts import SYSTEM_PROMPT_VI, FailReason, RolloutRecord, TaskType, load_config

_SQL_KEYWORDS: frozenset[str] = frozenset(
    {
        "ABS",
        "ALL",
        "ALTER",
        "AND",
        "AS",
        "ASC",
        "AVG",
        "BEGIN",
        "BETWEEN",
        "BY",
        "CASE",
        "CAST",
        "COALESCE",
        "COLLATE",
        "COMMIT",
        "COUNT",
        "CREATE",
        "CROSS",
        "CURRENT_DATE",
        "CURRENT_TIME",
        "CURRENT_TIMESTAMP",
        "DELETE",
        "DENSE_RANK",
        "DESC",
        "DISTINCT",
        "DROP",
        "ELSE",
        "END",
        "ESCAPE",
        "EXCEPT",
        "EXISTS",
        "FALSE",
        "FILTER",
        "FIRST_VALUE",
        "FOLLOWING",
        "FROM",
        "FULL",
        "GLOB",
        "GROUP",
        "HAVING",
        "IFNULL",
        "IN",
        "INNER",
        "INSERT",
        "INTEGER",
        "INTERSECT",
        "INTO",
        "IS",
        "ISNULL",
        "JOIN",
        "LAG",
        "LAST_VALUE",
        "LEAD",
        "LEFT",
        "LENGTH",
        "LIKE",
        "LIMIT",
        "LOWER",
        "MAX",
        "MIN",
        "NATURAL",
        "NOT",
        "NOTNULL",
        "NULL",
        "NULLIF",
        "NULLS",
        "NUMERIC",
        "OFFSET",
        "ON",
        "OR",
        "ORDER",
        "OUTER",
        "OVER",
        "PARTITION",
        "PRECEDING",
        "PRIMARY",
        "RANGE",
        "RANK",
        "REAL",
        "RECURSIVE",
        "REPLACE",
        "RIGHT",
        "ROLLBACK",
        "ROUND",
        "ROW",
        "ROW_NUMBER",
        "ROWS",
        "SELECT",
        "SET",
        "STRFTIME",
        "SUBSTR",
        "SUM",
        "TABLE",
        "TEMP",
        "TEMPORARY",
        "TEXT",
        "THEN",
        "TRANSACTION",
        "TRUE",
        "UNBOUNDED",
        "UNION",
        "UNIQUE",
        "UPDATE",
        "UPPER",
        "USING",
        "VALUES",
        "VIEW",
        "WHEN",
        "WHERE",
        "WINDOW",
        "WITH",
    }
)


def normalize_sql_for_dedupe(sql: str) -> str:
    """Chuẩn hóa câu SQL (bỏ comment, gom khoảng trắng, lowercase keyword, giữ nguyên literal '...')."""
    if not sql:
        return ""

    # Bước 1: Tokenize để tách an toàn literal '...', identifier "...", comment và phần code SQL.
    tokens: list[tuple[str, str]] = []  # (kind, text): 'str' | 'ident' | 'word' | 'ws' | 'punct'
    i = 0
    n = len(sql)

    while i < n:
        ch = sql[i]

        # Single-quoted string literal ('...'), giữ nguyên 100% nội dung
        if ch == "'":
            start = i
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            tokens.append(("str", sql[start:i]))
            continue

        # Double-quoted identifier ("..."), giữ nguyên nội dung
        if ch == '"':
            start = i
            i += 1
            while i < n:
                if sql[i] == '"':
                    if i + 1 < n and sql[i + 1] == '"':
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            tokens.append(("ident", sql[start:i]))
            continue

        # Line comment -- ...
        if ch == "-" and i + 1 < n and sql[i + 1] == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            tokens.append(("ws", " "))
            continue

        # Block comment /* ... */
        if ch == "/" and i + 1 < n and sql[i + 1] == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i = i + 2 if i + 1 < n else n
            tokens.append(("ws", " "))
            continue

        # Whitespace
        if ch.isspace():
            while i < n and sql[i].isspace():
                i += 1
            tokens.append(("ws", " "))
            continue

        # Identifier / SQL keyword
        if ch.isalpha() or ch == "_":
            start = i
            i += 1
            while i < n and (sql[i].isalnum() or sql[i] == "_"):
                i += 1
            word = sql[start:i]
            if word.upper() in _SQL_KEYWORDS:
                word = word.lower()
            tokens.append(("word", word))
            continue

        # Punctuation / operators / digits
        tokens.append(("punct", ch))
        i += 1

    # Bước 2: Gom khoảng trắng liên tiếp và chuẩn hóa khoảng trắng quanh `,`, `;`, `(`, `)`.
    collapsed: list[tuple[str, str]] = []
    for kind, text in tokens:
        if kind == "ws":
            if collapsed and collapsed[-1][0] != "ws":
                collapsed.append(("ws", " "))
        else:
            collapsed.append((kind, text))

    # Bỏ khoảng trắng đầu/cuối và dấu `;` dư ở cuối
    while collapsed and collapsed[0][0] == "ws":
        collapsed.pop(0)
    while collapsed and (collapsed[-1][0] == "ws" or (collapsed[-1][0] == "punct" and collapsed[-1][1] == ";")):
        collapsed.pop()

    # Chuẩn hóa khoảng trắng quanh dấu câu ngoài chuỗi literal
    out: list[tuple[str, str]] = []
    for idx, (kind, text) in enumerate(collapsed):
        if kind == "ws":
            prev_tok = out[-1] if out else None
            next_tok = collapsed[idx + 1] if idx + 1 < len(collapsed) else None
            if next_tok and next_tok[0] == "punct" and next_tok[1] in (",", ";", ")"):
                continue
            if prev_tok and prev_tok[0] == "punct" and prev_tok[1] == "(":
                continue
            out.append((kind, " "))
        elif kind == "punct" and text in (",", ";"):
            out.append((kind, text))
            next_tok = collapsed[idx + 1] if idx + 1 < len(collapsed) else None
            if next_tok and next_tok[0] != "ws":
                out.append(("ws", " "))
        else:
            out.append((kind, text))

    return "".join(text for _, text in out).strip()


def _load_rollouts(raw_path: Path) -> list[RolloutRecord]:
    if not raw_path.exists():
        raise FileNotFoundError(f"Không tìm thấy file rollouts: {raw_path}")
    records: list[RolloutRecord] = []
    with raw_path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Lỗi JSON tại {raw_path}:{line_no}: {exc}") from exc
            records.append(RolloutRecord.from_dict(data))
    return records


def _format_sql_fence(sql: str) -> str:
    return f"```sql\n{sql.strip()}\n```"


def _format_rejected_completion(rec: RolloutRecord) -> str:
    if rec.extracted_sql and rec.fail_reason not in (
        FailReason.EMPTY_OUTPUT.value,
        FailReason.NO_SQL_BLOCK.value,
        FailReason.MULTIPLE_SQL_BLOCKS.value,
    ):
        return _format_sql_fence(rec.extracted_sql)
    return rec.raw_output


def _select_representative_rejected(
    fail_records: list[RolloutRecord], max_examples: int = 20
) -> list[dict[str, Any]]:
    """Chọn tối đa max_examples mẫu FAIL đại diện, phủ đều các nhóm fail_reason và template."""
    non_api = [r for r in fail_records if r.fail_reason != FailReason.API_ERROR.value]
    api_errs = [r for r in fail_records if r.fail_reason == FailReason.API_ERROR.value]

    by_reason: dict[str, list[RolloutRecord]] = defaultdict(list)
    for rec in non_api:
        key = rec.fail_reason or "unknown"
        by_reason[key].append(rec)

    # Trong mỗi fail_reason, ưu tiên xoay vòng qua các template khác nhau để tăng tính đa dạng
    ordered_buckets: dict[str, list[RolloutRecord]] = {}
    for reason in sorted(by_reason.keys()):
        by_tpl: dict[str, list[RolloutRecord]] = defaultdict(list)
        for rec in by_reason[reason]:
            by_tpl[rec.template_id].append(rec)
        tpl_keys = sorted(by_tpl.keys())
        interleaved: list[RolloutRecord] = []
        while any(by_tpl[k] for k in tpl_keys):
            for k in tpl_keys:
                if by_tpl[k]:
                    interleaved.append(by_tpl[k].pop(0))
        ordered_buckets[reason] = interleaved

    selected: list[RolloutRecord] = []
    reason_keys = sorted(ordered_buckets.keys())
    while len(selected) < max_examples and any(ordered_buckets[k] for k in reason_keys):
        for k in reason_keys:
            if len(selected) >= max_examples:
                break
            if ordered_buckets[k]:
                selected.append(ordered_buckets[k].pop(0))

    # Nếu còn chỗ trống và có api_error, thêm tối đa 1 ví dụ api_error để minh họa trung thực
    if len(selected) < max_examples and api_errs:
        selected.append(api_errs[0])

    return [
        {
            "task_id": r.task_id,
            "template_id": r.template_id,
            "verdict": r.verdict,
            "fail_reason": r.fail_reason,
            "detail": r.detail,
            "extracted_sql": r.extracted_sql,
            "raw_output": r.raw_output,
        }
        for r in selected
    ]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _resolve_output_paths(
    config: dict[str, Any], output_dir: str | Path | None
) -> dict[str, Path]:
    paths_cfg = config.get("paths", {})
    if output_dir is not None:
        base = Path(output_dir)
        return {
            "dataset_sft": base / "dataset_sft.jsonl",
            "dataset_dpo": base / "dataset_dpo.jsonl",
            "rejected_examples": base / "rejected_examples.jsonl",
            "stats_summary": base / "stats_summary.json",
        }
    return {
        "dataset_sft": Path(paths_cfg.get("dataset_sft", "data/dataset_sft.jsonl")),
        "dataset_dpo": Path(paths_cfg.get("dataset_dpo", "data/dataset_dpo.jsonl")),
        "rejected_examples": Path(paths_cfg.get("rejected_examples", "data/rejected_examples.jsonl")),
        "stats_summary": Path(paths_cfg.get("stats_summary", "data/stats_summary.json")),
    }


def build_datasets_and_stats(
    raw_path: str | Path,
    config: dict[str, Any],
    *,
    output_dir: str | Path | None = None,
    max_rejected_examples: int = 20,
) -> dict[str, Any]:
    """Đọc raw_rollouts.jsonl, xuất dataset_sft/dpo/rejected và trả về stats_summary."""
    source_path = Path(raw_path)
    records = _load_rollouts(source_path)

    # Nhóm bản ghi theo task_id giữ nguyên thứ tự xuất hiện
    by_task: dict[str, list[RolloutRecord]] = defaultdict(list)
    for rec in records:
        by_task[rec.task_id].append(rec)

    total_rollouts = len(records)
    api_errors = sum(1 for r in records if r.fail_reason == FailReason.API_ERROR.value)
    valid_rollouts = total_rollouts - api_errors
    total_pass = sum(1 for r in records if r.verdict == "PASS")
    total_fail_non_api = valid_rollouts - total_pass
    total_fail_all = total_rollouts - total_pass
    pass_rate_valid = round(total_pass / valid_rollouts, 4) if valid_rollouts else 0.0
    pass_rate_overall = round(total_pass / total_rollouts, 4) if total_rollouts else 0.0

    # Phân loại từng task
    select_tasks = 0
    mutation_tasks = 0
    tasks_any_pass = 0
    tasks_mixed = 0
    tasks_all_pass = 0
    tasks_all_fail = 0
    tasks_no_valid = 0

    tpl_buckets: dict[str, dict[str, Any]] = {}
    type_buckets: dict[str, dict[str, Any]] = {
        TaskType.SELECT.value: {
            "tasks": 0,
            "total_rollouts": 0,
            "valid_rollouts": 0,
            "api_errors": 0,
            "pass": 0,
            "fail_non_api": 0,
        },
        TaskType.MUTATION.value: {
            "tasks": 0,
            "total_rollouts": 0,
            "valid_rollouts": 0,
            "api_errors": 0,
            "pass": 0,
            "fail_non_api": 0,
        },
    }

    sft_rows: list[dict[str, Any]] = []
    sft_seen_keys: set[tuple[str, str]] = set()
    sft_raw_pass_count = 0

    dpo_rows: list[dict[str, Any]] = []
    dpo_tasks_covered = 0

    for task_id, task_recs in by_task.items():
        first = task_recs[0]
        t_type = first.task_type
        tpl_id = first.template_id

        if t_type == TaskType.SELECT.value:
            select_tasks += 1
        elif t_type == TaskType.MUTATION.value:
            mutation_tasks += 1

        if t_type not in type_buckets:
            type_buckets[t_type] = {
                "tasks": 0,
                "total_rollouts": 0,
                "valid_rollouts": 0,
                "api_errors": 0,
                "pass": 0,
                "fail_non_api": 0,
            }
        type_buckets[t_type]["tasks"] += 1

        if tpl_id not in tpl_buckets:
            tpl_buckets[tpl_id] = {
                "task_type": t_type,
                "tasks": 0,
                "total_rollouts": 0,
                "valid_rollouts": 0,
                "api_errors": 0,
                "pass": 0,
                "fail_non_api": 0,
                "tasks_any_pass": 0,
                "tasks_mixed": 0,
                "tasks_all_pass": 0,
                "tasks_all_fail": 0,
            }
        tpl_stat = tpl_buckets[tpl_id]
        tpl_stat["tasks"] += 1

        task_valid = [r for r in task_recs if r.fail_reason != FailReason.API_ERROR.value]
        task_api_errs = len(task_recs) - len(task_valid)
        task_passes = [r for r in task_valid if r.verdict == "PASS"]
        task_fails = [r for r in task_valid if r.verdict != "PASS"]

        type_buckets[t_type]["total_rollouts"] += len(task_recs)
        type_buckets[t_type]["valid_rollouts"] += len(task_valid)
        type_buckets[t_type]["api_errors"] += task_api_errs
        type_buckets[t_type]["pass"] += len(task_passes)
        type_buckets[t_type]["fail_non_api"] += len(task_fails)

        tpl_stat["total_rollouts"] += len(task_recs)
        tpl_stat["valid_rollouts"] += len(task_valid)
        tpl_stat["api_errors"] += task_api_errs
        tpl_stat["pass"] += len(task_passes)
        tpl_stat["fail_non_api"] += len(task_fails)

        if not task_valid:
            tasks_no_valid += 1
        elif task_passes and task_fails:
            tasks_any_pass += 1
            tasks_mixed += 1
            tpl_stat["tasks_any_pass"] += 1
            tpl_stat["tasks_mixed"] += 1
        elif task_passes and not task_fails:
            tasks_any_pass += 1
            tasks_all_pass += 1
            tpl_stat["tasks_any_pass"] += 1
            tpl_stat["tasks_all_pass"] += 1
        else:
            tasks_all_fail += 1
            tpl_stat["tasks_all_fail"] += 1

        # Xây dựng mẫu SFT (dedupe theo (task_id, normalized_sql))
        deduped_chosen: list[RolloutRecord] = []
        for rec in task_passes:
            if not rec.extracted_sql or not rec.extracted_sql.strip():
                continue
            sft_raw_pass_count += 1
            norm_sql = normalize_sql_for_dedupe(rec.extracted_sql)
            dedupe_key = (task_id, norm_sql)
            if dedupe_key in sft_seen_keys:
                continue
            sft_seen_keys.add(dedupe_key)
            deduped_chosen.append(rec)
            sft_rows.append(
                {
                    "task_id": rec.task_id,
                    "template_id": rec.template_id,
                    "task_type": rec.task_type,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT_VI},
                        {"role": "user", "content": rec.prompt},
                        {"role": "assistant", "content": _format_sql_fence(rec.extracted_sql)},
                    ],
                    "metadata": {
                        "model": rec.model,
                        "verifier_version": rec.verifier_version,
                        "seed_public": rec.seed_public,
                        "rollout_idx": rec.rollout_idx,
                    },
                }
            )

        # Xây dựng cặp DPO cho các task có cả PASS và FAIL (không tính api_error)
        if deduped_chosen and task_fails:
            # Dedupe rejected theo (fail_reason, normalized_sql hoặc raw_output)
            unique_fails_by_reason: dict[str, list[RolloutRecord]] = defaultdict(list)
            seen_rej_keys: set[tuple[str, str]] = set()
            for rej in task_fails:
                reason_key = rej.fail_reason or "unknown"
                rej_sig = (
                    normalize_sql_for_dedupe(rej.extracted_sql)
                    if rej.extracted_sql
                    else rej.raw_output.strip()
                )
                rkey = (reason_key, rej_sig)
                if rkey in seen_rej_keys:
                    continue
                seen_rej_keys.add(rkey)
                unique_fails_by_reason[reason_key].append(rej)

            # Sắp xếp round-robin theo fail_reason để ưu tiên đa dạng lỗi
            ordered_fails: list[RolloutRecord] = []
            rkeys = sorted(unique_fails_by_reason.keys())
            while any(unique_fails_by_reason[k] for k in rkeys):
                for k in rkeys:
                    if unique_fails_by_reason[k]:
                        ordered_fails.append(unique_fails_by_reason[k].pop(0))

            if ordered_fails:
                dpo_tasks_covered += 1
                for chosen in deduped_chosen:
                    assert chosen.extracted_sql is not None
                    chosen_text = _format_sql_fence(chosen.extracted_sql)
                    for rej in ordered_fails:
                        dpo_rows.append(
                            {
                                "task_id": task_id,
                                "template_id": chosen.template_id,
                                "task_type": chosen.task_type,
                                "prompt": chosen.prompt,
                                "chosen": chosen_text,
                                "rejected": _format_rejected_completion(rej),
                                "fail_reason": rej.fail_reason,
                                "rejected_detail": rej.detail,
                            }
                        )

    # Tính pass_rate cho từng nhóm
    for b in type_buckets.values():
        b["pass_rate_valid"] = (
            round(b["pass"] / b["valid_rollouts"], 4) if b["valid_rollouts"] else 0.0
        )
    by_template_sorted: dict[str, dict[str, Any]] = {}
    for tpl_id in sorted(tpl_buckets.keys()):
        b = tpl_buckets[tpl_id]
        b["pass_rate_valid"] = (
            round(b["pass"] / b["valid_rollouts"], 4) if b["valid_rollouts"] else 0.0
        )
        by_template_sorted[tpl_id] = b

    # Thống kê phân bố fail_reason
    fail_records = [r for r in records if r.verdict != "PASS"]
    fail_counter = Counter(r.fail_reason or "unknown" for r in fail_records)
    fail_reason_counts = dict(sorted(fail_counter.items(), key=lambda kv: (-kv[1], kv[0])))

    rejected_examples = _select_representative_rejected(
        fail_records, max_examples=max_rejected_examples
    )

    # Thống kê latency trên các lượt không lỗi API
    valid_latencies = [
        r.latency_sec for r in records if r.fail_reason != FailReason.API_ERROR.value
    ]
    latency_stats = {
        "avg": round(statistics.mean(valid_latencies), 3) if valid_latencies else 0.0,
        "median": round(statistics.median(valid_latencies), 3) if valid_latencies else 0.0,
        "min": round(min(valid_latencies), 3) if valid_latencies else 0.0,
        "max": round(max(valid_latencies), 3) if valid_latencies else 0.0,
    }

    out_paths = _resolve_output_paths(config, output_dir=output_dir)
    _write_jsonl(out_paths["dataset_sft"], sft_rows)
    _write_jsonl(out_paths["dataset_dpo"], dpo_rows)
    _write_jsonl(out_paths["rejected_examples"], rejected_examples)

    summary: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_raw_path": str(source_path.as_posix()),
        "models_used": sorted({r.model for r in records}),
        "temperatures_used": sorted({r.temperature for r in records}),
        "verifier_versions_used": sorted({r.verifier_version for r in records}),
        "counts": {
            "total_tasks": len(by_task),
            "select_tasks": select_tasks,
            "mutation_tasks": mutation_tasks,
            "total_rollouts": total_rollouts,
            "api_errors": api_errors,
            "valid_rollouts": valid_rollouts,
            "total_pass": total_pass,
            "total_fail_non_api": total_fail_non_api,
            "total_fail_all": total_fail_all,
            "pass_rate_valid": pass_rate_valid,
            "pass_rate_overall": pass_rate_overall,
            "tasks_any_pass": tasks_any_pass,
            "tasks_mixed": tasks_mixed,
            "tasks_all_pass": tasks_all_pass,
            "tasks_all_fail": tasks_all_fail,
            "tasks_no_valid_rollouts": tasks_no_valid,
        },
        "datasets": {
            "sft_raw_pass_count": sft_raw_pass_count,
            "sft_deduped_count": len(sft_rows),
            "sft_duplicates_removed": sft_raw_pass_count - len(sft_rows),
            "dpo_pairs_count": len(dpo_rows),
            "dpo_tasks_covered": dpo_tasks_covered,
            "rejected_examples_count": len(rejected_examples),
        },
        "fail_reason_counts": fail_reason_counts,
        "by_task_type": type_buckets,
        "by_template": by_template_sorted,
        "latency_sec": latency_stats,
        "output_files": {k: str(v.as_posix()) for k, v in out_paths.items()},
    }

    out_paths["stats_summary"].parent.mkdir(parents=True, exist_ok=True)
    with out_paths["stats_summary"].open("w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    return summary


def sample_for_manual_audit(
    raw_path: str | Path, n: int = 15, seed: int = 19
) -> list[RolloutRecord]:
    """Lấy mẫu ngẫu nhiên có phân tầng (PASS & FAIL) để chấm tay đối chứng với verifier."""
    records = [
        r
        for r in _load_rollouts(Path(raw_path))
        if r.fail_reason != FailReason.API_ERROR.value
    ]
    if not records or n <= 0:
        return []

    rng = random.Random(seed)
    passes = [r for r in records if r.verdict == "PASS"]
    fails = [r for r in records if r.verdict != "PASS"]
    rng.shuffle(passes)
    rng.shuffle(fails)

    target_pass = min(len(passes), max(1, n // 2)) if passes else 0
    target_fail = min(len(fails), n - target_pass)
    if target_pass + target_fail < n:
        rem = n - (target_pass + target_fail)
        extra_pass = min(len(passes) - target_pass, rem)
        target_pass += extra_pass

    sampled = passes[:target_pass] + fails[:target_fail]
    rng.shuffle(sampled)
    return sampled


def print_stats_report(summary: dict[str, Any]) -> None:
    """In bảng thống kê rõ ràng, dễ đối chiếu vào README."""
    c = summary["counts"]
    d = summary["datasets"]
    lat = summary["latency_sec"]

    print("=== DATASET & ROLLOUT STATS SUMMARY ===")
    print(f"Source        : {summary['source_raw_path']}")
    print(f"Models        : {', '.join(summary['models_used']) or 'N/A'}")
    print(f"Verifier      : {', '.join(summary['verifier_versions_used']) or 'N/A'}")
    print(
        f"Tasks         : {c['total_tasks']} "
        f"({c['select_tasks']} SELECT + {c['mutation_tasks']} MUTATION)"
    )
    print(
        f"Rollouts      : {c['total_rollouts']} total | {c['valid_rollouts']} valid "
        f"| {c['api_errors']} api_errors"
    )
    print(
        f"Verdict       : PASS {c['total_pass']}/{c['valid_rollouts']} "
        f"({c['pass_rate_valid']:.1%} valid; {c['pass_rate_overall']:.1%} overall)"
    )
    print(
        f"Task buckets  : any_pass={c['tasks_any_pass']} | mixed(DPO)={c['tasks_mixed']} "
        f"| all_pass={c['tasks_all_pass']} | all_fail={c['tasks_all_fail']}"
    )
    print(
        f"Datasets      : SFT {d['sft_raw_pass_count']} -> {d['sft_deduped_count']} deduped "
        f"(removed {d['sft_duplicates_removed']}) | DPO {d['dpo_pairs_count']} pairs "
        f"({d['dpo_tasks_covered']} tasks) | Rejected samples {d['rejected_examples_count']}"
    )
    print(
        f"Latency (s)   : avg={lat['avg']:.2f} | median={lat['median']:.2f} "
        f"| min={lat['min']:.2f} | max={lat['max']:.2f}"
    )

    print("\n--- Breakdown by Template ---")
    print(f"{'Template':<32} | {'Type':<8} | {'PASS/Valid':<10} | {'Rate':>6} | {'Mixed/Tasks':<11}")
    print("-" * 79)
    for tpl_id, row in summary["by_template"].items():
        pv = f"{row['pass']}/{row['valid_rollouts']}"
        mt = f"{row['tasks_mixed']}/{row['tasks']}"
        print(
            f"{tpl_id:<32} | {row['task_type']:<8} | {pv:<10} "
            f"| {row['pass_rate_valid']:>5.1%} | {mt:<11}"
        )

    print("\n--- Fail Reason Distribution ---")
    if summary["fail_reason_counts"]:
        for reason, cnt in summary["fail_reason_counts"].items():
            print(f"  - {reason:<26}: {cnt}")
    else:
        print("  (Không có mẫu FAIL)")

    print("\n--- Output Files ---")
    for name, path in summary["output_files"].items():
        print(f"  - {name:<20}: {path}")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Lọc dataset SFT/DPO/rejected và tính bảng thống kê tái lập từ raw_rollouts.jsonl."
    )
    parser.add_argument(
        "--config",
        default="configs/experiment.json",
        help="Đường dẫn file cấu hình experiment JSON.",
    )
    parser.add_argument(
        "--input",
        default=None,
        help="Đường dẫn file rollouts JSONL đầu vào (mặc định dùng paths.raw_rollouts trong config).",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Thư mục xuất thay thế cho dataset_sft/dpo/rejected và stats_summary (hữu ích khi test pilot/mock).",
    )
    parser.add_argument(
        "--max-rejected",
        type=int,
        default=20,
        help="Số lượng tối đa mẫu đại diện trong rejected_examples.jsonl (mặc định 20).",
    )
    parser.add_argument(
        "--sample-audit",
        type=int,
        default=0,
        help="Nếu > 0, in thêm N mẫu ngẫu nhiên (PASS & FAIL) để chấm tay đối chứng.",
    )
    parser.add_argument(
        "--audit-seed",
        type=int,
        default=19,
        help="Seed lấy mẫu chấm tay đối chứng (mặc định 19).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    raw_path = args.input or cfg.get("paths", {}).get("raw_rollouts", "data/raw_rollouts.jsonl")

    summary = build_datasets_and_stats(
        raw_path=raw_path,
        config=cfg,
        output_dir=args.output_dir,
        max_rejected_examples=args.max_rejected,
    )
    print_stats_report(summary)

    if args.sample_audit > 0:
        samples = sample_for_manual_audit(raw_path, n=args.sample_audit, seed=args.audit_seed)
        print(f"\n=== MANUAL AUDIT SAMPLE ({len(samples)} records, seed={args.audit_seed}) ===")
        for idx, rec in enumerate(samples, start=1):
            print(
                f"\n[{idx}] {rec.task_id} (rollout={rec.rollout_idx}) "
                f"| verdict={rec.verdict} | fail_reason={rec.fail_reason}"
            )
            print(f"    detail: {rec.detail}")
            if rec.extracted_sql:
                print(f"    sql   : {rec.extracted_sql.replace(chr(10), ' ')}")
            else:
                preview = rec.raw_output[:160].replace("\n", " ")
                print(f"    raw   : {preview!r}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
