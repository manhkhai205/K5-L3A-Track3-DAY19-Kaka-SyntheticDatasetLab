"""Unit & integration tests for generator, SQL dedupe, dataset builders, and stats (@ducanh005)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

try:
    import httpx
except ImportError:  # openai >= 3.x bundles httpx2 instead of httpx
    import httpx2 as httpx  # type: ignore[no-redef]
import pytest
from openai import AuthenticationError, InternalServerError, RateLimitError

from src.contracts import (
    SYSTEM_PROMPT_VI,
    FailReason,
    RolloutRecord,
    TaskType,
    load_config,
)
from src.generator import (
    _get_api_key,
    call_openrouter,
    list_free_models,
    run_generation,
    select_available_model,
)
from src.stats import (
    build_datasets_and_stats,
    normalize_sql_for_dedupe,
    sample_for_manual_audit,
)
from src.tasks import build_tasks


def _fake_http_response(status_code: int, headers: dict[str, str] | None = None) -> httpx.Response:
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    return httpx.Response(status_code=status_code, request=req, headers=headers or {})


def _fake_completion(content: str) -> Any:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )


def test_normalize_sql_for_dedupe_comments_whitespace_keywords_and_literals() -> None:
    sql_a = """
    -- Lấy doanh thu theo kho
    SELECT   w.warehouse_id ,  COALESCE( SUM( oi.qty ) , 0.0 ) AS total_qty
    FROM warehouses w /* comment block */
    WHERE o.status = 'Completed -- NOT a comment,  KEEP   spaces'
      AND o.note != 'It''s /* Still Literal */' ;
    """
    sql_b = (
        "select w.warehouse_id, coalesce(sum(oi.qty), 0.0) as total_qty "
        "from warehouses w "
        "where o.status = 'Completed -- NOT a comment,  KEEP   spaces' "
        "and o.note != 'It''s /* Still Literal */'"
    )

    norm_a = normalize_sql_for_dedupe(sql_a)
    norm_b = normalize_sql_for_dedupe(sql_b)
    assert norm_a == norm_b
    assert "'Completed -- NOT a comment,  KEEP   spaces'" in norm_a
    assert "'It''s /* Still Literal */'" in norm_a

    # Đảm bảo comment không làm dính token
    assert normalize_sql_for_dedupe("SELECT--c\n1/*b*/FROM t;") == "select 1 from t"

    # Phân biệt literal hoa/thường
    assert normalize_sql_for_dedupe("SELECT 'A'") != normalize_sql_for_dedupe("SELECT 'a'")

    # Multi-statement mutation
    m1 = normalize_sql_for_dedupe("UPDATE inventory SET stock_qty = 1;\nUPDATE orders SET status = 'cancelled'; ;")
    m2 = normalize_sql_for_dedupe("update inventory set stock_qty = 1; update orders set status = 'cancelled'")
    assert m1 == m2


def test_list_free_models_and_select_available_model() -> None:
    fake_client = SimpleNamespace(
        models=SimpleNamespace(
            list=lambda: SimpleNamespace(
                data=[
                    SimpleNamespace(id="openai/gpt-4o"),
                    SimpleNamespace(id="nvidia/nemotron-3.5-super-vl:free"),
                    SimpleNamespace(id="baidu/ernie-5.5-flash-preview:free"),
                    SimpleNamespace(id="anthropic/claude-sonnet"),
                ]
            )
        )
    )
    free = list_free_models("dummy-key", client=fake_client)
    assert free == [
        "baidu/ernie-5.5-flash-preview:free",
        "nvidia/nemotron-3.5-super-vl:free",
    ]

    cfg = load_config("configs/experiment.json")
    # Primary không có trong list giả -> rơi về fallback đầu tiên khả dụng
    chosen = select_available_model(cfg, client=fake_client)
    assert chosen == "nvidia/nemotron-3.5-super-vl:free"


def test_get_api_key_rejects_placeholder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-replace-with-your-key")
    with pytest.raises(ValueError, match="placeholder"):
        _get_api_key("sk-or-v1-replace-with-your-key")
    with pytest.raises(ValueError):
        _get_api_key("")


def test_call_openrouter_extra_body_reasoning_and_retry_backoff() -> None:
    cfg = load_config("configs/experiment.json")
    seen_kwargs: list[dict[str, Any]] = []
    slept: list[float] = []
    attempts = {"count": 0}

    def fake_create(**kwargs: Any) -> Any:
        seen_kwargs.append(kwargs)
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RateLimitError(
                "rate limited",
                response=_fake_http_response(429, headers={"Retry-After": "1.25"}),
                body=None,
            )
        if attempts["count"] == 2:
            raise InternalServerError(
                "upstream 502",
                response=_fake_http_response(502),
                body=None,
            )
        return _fake_completion("```sql\nSELECT 1;\n```")

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )

    out, latency = call_openrouter(
        "Test prompt",
        cfg,
        model=cfg["openrouter"]["primary_model"],
        client=fake_client,
        sleep_fn=slept.append,
    )
    assert out == "```sql\nSELECT 1;\n```"
    assert latency >= 0.0
    assert attempts["count"] == 3
    assert slept == [1.25, 4.0]  # attempt 0 dùng Retry-After=1.25; attempt 1 dùng 2.0 * 2^1 = 4.0
    assert seen_kwargs[0]["extra_body"] == {"reasoning": {"enabled": False}}
    assert seen_kwargs[0]["max_tokens"] == 1536
    assert seen_kwargs[0]["messages"][0]["content"] == SYSTEM_PROMPT_VI


def test_call_openrouter_fails_fast_on_401_and_daily_quota() -> None:
    cfg = load_config("configs/experiment.json")
    calls = {"n": 0}

    def fake_create_401(**kwargs: Any) -> Any:
        calls["n"] += 1
        raise AuthenticationError(
            "invalid api key",
            response=_fake_http_response(401),
            body=None,
        )

    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create_401))
    )
    with pytest.raises(AuthenticationError):
        call_openrouter("prompt", cfg, model="m:free", client=fake_client, sleep_fn=lambda _: None)
    assert calls["n"] == 1

    # Daily free-tier quota limit (free-models-per-day) không retry vô ích
    daily_calls = {"n": 0}

    def fake_create_daily(**kwargs: Any) -> Any:
        daily_calls["n"] += 1
        raise RateLimitError(
            "Rate limit exceeded: free-models-per-day.",
            response=_fake_http_response(429),
            body=None,
        )

    fake_client_daily = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create_daily))
    )
    with pytest.raises(RateLimitError):
        call_openrouter("prompt", cfg, model="m:free", client=fake_client_daily, sleep_fn=lambda _: None)
    assert daily_calls["n"] == 1


def test_run_generation_mock_resume_and_api_error_logging(tmp_path: Path) -> None:
    cfg = load_config("configs/experiment.json")
    pilot_tasks = build_tasks(cfg, seeds_per_template=1)
    out_file = tmp_path / "pilot_mock.jsonl"

    # 1. Chạy full pilot mock (9 tasks x 2 rollouts = 18)
    recs = run_generation(
        pilot_tasks, cfg, mode="pilot", mock=True, output_path=out_file
    )
    assert len(recs) == 18
    lines = [ln for ln in out_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 18

    # 2. Giả lập bị ngắt sau 5 dòng rồi resume -> không trùng lặp, đủ 18 dòng
    partial_file = tmp_path / "partial.jsonl"
    partial_file.write_text("\n".join(lines[:5]) + "\n", encoding="utf-8")
    resumed = run_generation(
        pilot_tasks, cfg, mode="pilot", mock=True, output_path=partial_file, resume=True
    )
    assert len(resumed) == 18
    keys = [(r.task_id, r.rollout_idx) for r in resumed]
    assert len(set(keys)) == 18

    # 3. Live mode với mocked client bị 503 ở rollout 0 và thành công ở rollout 1
    call_idx = {"n": 0}
    sample_task = pilot_tasks[0]

    def fake_create(**kwargs: Any) -> Any:
        call_idx["n"] += 1
        if call_idx["n"] <= 2:  # max_retries=1 -> thất bại cả 2 lần ở rollout 0
            raise InternalServerError(
                "service down", response=_fake_http_response(503), body=None
            )
        return _fake_completion(f"```sql\n{sample_task.reference_sql}\n```")

    cfg_fast = json.loads(json.dumps(cfg))
    cfg_fast["openrouter"]["max_retries"] = 1
    cfg_fast["openrouter"]["request_delay_seconds"] = 0.0
    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
    )
    live_out = tmp_path / "live_sim.jsonl"
    live_recs = run_generation(
        [sample_task],
        cfg_fast,
        mode="pilot",
        mock=False,
        output_path=live_out,
        client=fake_client,
        sleep_fn=lambda _: None,
    )
    assert len(live_recs) == 2
    assert live_recs[0].verdict == "FAIL"
    assert live_recs[0].fail_reason == FailReason.API_ERROR.value
    assert live_recs[1].verdict == "PASS"
    assert live_recs[1].fail_reason is None


def test_build_datasets_and_stats_end_to_end_and_exact_invariants(tmp_path: Path) -> None:
    cfg = load_config("configs/experiment.json")
    main_tasks = build_tasks(cfg, seeds_per_template=3)
    raw_file = tmp_path / "raw_mock.jsonl"

    recs = run_generation(
        main_tasks, cfg, mode="main", mock=True, output_path=raw_file
    )
    assert len(recs) == 108

    # Thêm 1 bản ghi api_error để kiểm tra thống kê tách bạch valid vs api_error
    extra_api_err = RolloutRecord(
        task_id=main_tasks[0].task_id,
        template_id=main_tasks[0].template_id,
        task_type=main_tasks[0].task_type,
        seed_public=main_tasks[0].seed_public,
        seed_hidden=main_tasks[0].seed_hidden,
        rollout_idx=99,
        model=recs[0].model,
        temperature=0.75,
        prompt=main_tasks[0].prompt_vi,
        raw_output="",
        extracted_sql=None,
        verdict="FAIL",
        fail_reason=FailReason.API_ERROR.value,
        detail="Simulated 429 exhausted",
        verifier_version="v2",
        latency_sec=1.0,
        timestamp_utc="2026-12-03T13:00:00Z",
    )
    with raw_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(extra_api_err.to_dict(), ensure_ascii=False) + "\n")

    out_dir = tmp_path / "artifacts"
    summary = build_datasets_and_stats(raw_file, cfg, output_dir=out_dir)

    c = summary["counts"]
    d = summary["datasets"]

    assert c["total_tasks"] == 27
    assert c["select_tasks"] == 15
    assert c["mutation_tasks"] == 12
    assert c["total_rollouts"] == 109
    assert c["api_errors"] == 1
    assert c["valid_rollouts"] == 108
    assert c["total_pass"] + c["total_fail_non_api"] == c["valid_rollouts"]
    assert c["total_pass"] + c["total_fail_all"] == c["total_rollouts"]
    assert sum(summary["fail_reason_counts"].values()) == c["total_fail_all"]
    assert (
        c["tasks_mixed"]
        + c["tasks_all_pass"]
        + c["tasks_all_fail"]
        + c["tasks_no_valid_rollouts"]
        == c["total_tasks"]
    )
    assert c["tasks_any_pass"] == c["tasks_mixed"] + c["tasks_all_pass"]

    # Kiểm tra dedupe hoạt động (mock sinh các câu PASS lặp và khác casing/comment)
    assert d["sft_raw_pass_count"] == c["total_pass"]
    assert 0 < d["sft_deduped_count"] < d["sft_raw_pass_count"]
    assert d["sft_duplicates_removed"] == d["sft_raw_pass_count"] - d["sft_deduped_count"]

    # Kiểm tra schema dataset_sft.jsonl
    sft_path = out_dir / "dataset_sft.jsonl"
    sft_rows = [json.loads(ln) for ln in sft_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(sft_rows) == d["sft_deduped_count"]
    seen_sft_keys: set[tuple[str, str]] = set()
    for row in sft_rows:
        assert [m["role"] for m in row["messages"]] == ["system", "user", "assistant"]
        assert row["messages"][0]["content"] == SYSTEM_PROMPT_VI
        assert row["messages"][2]["content"].startswith("```sql\n")
        inner_sql = row["messages"][2]["content"].removeprefix("```sql\n").removesuffix("\n```")
        key = (row["task_id"], normalize_sql_for_dedupe(inner_sql))
        assert key not in seen_sft_keys
        seen_sft_keys.add(key)

    # Kiểm tra schema dataset_dpo.jsonl (không chứa api_error)
    dpo_path = out_dir / "dataset_dpo.jsonl"
    dpo_rows = [json.loads(ln) for ln in dpo_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(dpo_rows) == d["dpo_pairs_count"]
    assert d["dpo_pairs_count"] > 0
    assert d["dpo_tasks_covered"] == c["tasks_mixed"]
    for row in dpo_rows:
        assert row["fail_reason"] != FailReason.API_ERROR.value
        assert row["chosen"] != row["rejected"]
        assert "prompt" in row and "rejected_detail" in row

    # Kiểm tra rejected_examples.jsonl (<= 20 và phủ các fail_reason khác nhau)
    rej_path = out_dir / "rejected_examples.jsonl"
    rej_rows = [json.loads(ln) for ln in rej_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert 0 < len(rej_rows) <= 20
    non_api_reasons_present = {
        r for r in summary["fail_reason_counts"] if r != FailReason.API_ERROR.value
    }
    rej_reasons = {r["fail_reason"] for r in rej_rows}
    assert non_api_reasons_present.issubset(rej_reasons)

    # Kiểm tra stats_summary.json khớp dict trả về
    saved_summary = json.loads((out_dir / "stats_summary.json").read_text(encoding="utf-8"))
    assert saved_summary == summary

    # Kiểm tra lấy mẫu chấm tay đối chứng (deterministic, gồm cả PASS & FAIL, loại api_error)
    audit_1 = sample_for_manual_audit(raw_file, n=15, seed=19)
    audit_2 = sample_for_manual_audit(raw_file, n=15, seed=19)
    assert len(audit_1) == 15
    assert [r.task_id for r in audit_1] == [r.task_id for r in audit_2]
    assert all(r.fail_reason != FailReason.API_ERROR.value for r in audit_1)
    assert any(r.verdict == "PASS" for r in audit_1)
    assert any(r.verdict == "FAIL" for r in audit_1)
