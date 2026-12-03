"""OpenRouter API rollout generator with retry/backoff, pilot/main presets, and mock mode.

Owner: @ducanh005
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    OpenAI,
    RateLimitError,
)

from src.contracts import (
    SYSTEM_PROMPT_VI,
    FailReason,
    RolloutRecord,
    TaskSpec,
    TaskType,
    load_config,
)
from src.tasks import build_tasks
from src.verifier import verify_v1, verify_v2

_PLACEHOLDER_MARKERS = ("replace-with-your-key", "your-api-key", "changeme", "xxx")


def _get_openrouter_headers() -> dict[str, str]:
    headers: dict[str, str] = {}
    site_url = os.getenv("OPENROUTER_SITE_URL", "").strip()
    app_name = os.getenv("OPENROUTER_APP_NAME", "").strip()
    if site_url:
        headers["HTTP-Referer"] = site_url
    if app_name:
        headers["X-Title"] = app_name
    return headers


def _get_api_key(explicit_key: str | None = None) -> str:
    load_dotenv()
    api_key = (explicit_key if explicit_key is not None else os.getenv("OPENROUTER_API_KEY", "")).strip()
    if not api_key:
        raise ValueError(
            "OPENROUTER_API_KEY chưa được cấu hình. Hãy điền key thật vào file `.env` "
            "hoặc export biến môi trường OPENROUTER_API_KEY."
        )
    low = api_key.lower()
    if any(marker in low for marker in _PLACEHOLDER_MARKERS):
        raise ValueError(
            "OPENROUTER_API_KEY đang là giá trị placeholder trong `.env`. "
            "Hãy thay bằng OpenRouter API key thật (hoặc chạy với `--mock` để test offline)."
        )
    return api_key


def _make_client(api_key: str, base_url: str, timeout_seconds: float = 60.0) -> OpenAI:
    return OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=timeout_seconds,
        max_retries=0,  # retry/backoff do call_openrouter tự kiểm soát rõ ràng
        default_headers=_get_openrouter_headers() or None,
    )


def list_free_models(
    api_key: str,
    base_url: str = "https://openrouter.ai/api/v1",
    *,
    client: Any | None = None,
) -> list[str]:
    """Truy vấn endpoint /models của OpenRouter và trả về danh sách model `:free` khả dụng."""
    resolved_client = client
    if resolved_client is None:
        key = _get_api_key(api_key)
        resolved_client = _make_client(key, base_url=base_url, timeout_seconds=30.0)

    response = resolved_client.models.list()
    models_data = getattr(response, "data", response)
    free_ids: list[str] = []
    for item in models_data:
        model_id = getattr(item, "id", None)
        if model_id is None and isinstance(item, dict):
            model_id = item.get("id")
        if isinstance(model_id, str) and model_id.endswith(":free"):
            free_ids.append(model_id)
    return sorted(set(free_ids))


def select_available_model(
    config: dict[str, Any],
    api_key: str | None = None,
    *,
    client: Any | None = None,
) -> str:
    """Kiểm tra primary_model và fallback_models trên /models, chọn model đầu tiên khả dụng."""
    or_cfg = config.get("openrouter", {})
    base_url = str(or_cfg.get("base_url", "https://openrouter.ai/api/v1"))
    primary = str(or_cfg["primary_model"])
    candidates = [primary] + [str(m) for m in or_cfg.get("fallback_models", [])]

    key = _get_api_key(api_key) if client is None else (api_key or "")
    free_models = set(list_free_models(key, base_url=base_url, client=client))
    for candidate in candidates:
        if candidate in free_models:
            return candidate
    raise RuntimeError(
        f"Không tìm thấy model khả dụng nào trong {candidates}. "
        f"Tổng số model `:free` hiện có trên OpenRouter: {len(free_models)}."
    )


def _extract_message_content(response: Any) -> str:
    choices = getattr(response, "choices", None)
    if not choices:
        return ""
    message = getattr(choices[0], "message", None)
    if message is None:
        return ""
    content = getattr(message, "content", None)
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif hasattr(part, "text") and isinstance(part.text, str):
                parts.append(part.text)
        return "".join(parts)
    return str(content)


def _retry_after_seconds(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        val = float(raw)
        return max(0.0, min(val, 60.0))
    except (TypeError, ValueError):
        return None


def _is_retryable_error(exc: Exception) -> bool:
    if isinstance(exc, AuthenticationError):
        return False
    msg_low = str(exc).lower()
    if "free-models-per-day" in msg_low or "requests per day" in msg_low:
        return False
    if isinstance(exc, (RateLimitError, APITimeoutError, APIConnectionError)):
        return True
    if isinstance(exc, APIStatusError):
        status = getattr(exc, "status_code", None)
        return status in (408, 429) or (isinstance(status, int) and status >= 500)
    return False


def call_openrouter(
    prompt: str,
    config: dict[str, Any],
    model: str,
    *,
    client: Any | None = None,
    system_prompt: str = SYSTEM_PROMPT_VI,
    sleep_fn: Any = time.sleep,
) -> tuple[str, float]:
    """Gọi OpenRouter chat completions với retry/backoff; trả về (raw_output, latency_sec)."""
    or_cfg = config.get("openrouter", {})
    base_url = str(or_cfg.get("base_url", "https://openrouter.ai/api/v1"))
    temperature = float(or_cfg.get("temperature", 0.75))
    max_tokens = int(or_cfg.get("max_tokens", 1536))
    timeout_seconds = float(or_cfg.get("timeout_seconds", 60))
    max_retries = int(or_cfg.get("max_retries", 4))
    backoff_base = float(or_cfg.get("backoff_base_seconds", 2.0))
    reasoning_cfg = or_cfg.get("reasoning")

    resolved_client = client
    if resolved_client is None:
        api_key = _get_api_key()
        resolved_client = _make_client(api_key, base_url=base_url, timeout_seconds=timeout_seconds)

    request_kwargs: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "timeout": timeout_seconds,
    }
    if reasoning_cfg is not None:
        request_kwargs["extra_body"] = {"reasoning": reasoning_cfg}

    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        t0 = time.perf_counter()
        try:
            response = resolved_client.chat.completions.create(**request_kwargs)
            latency = round(time.perf_counter() - t0, 3)
            raw_output = _extract_message_content(response)
            return raw_output, latency
        except Exception as exc:
            last_exc = exc
            if attempt >= max_retries or not _is_retryable_error(exc):
                raise
            retry_after = _retry_after_seconds(exc)
            delay = (
                retry_after
                if retry_after is not None
                else min(backoff_base * (2**attempt), 60.0)
            )
            print(
                f"  [retry {attempt + 1}/{max_retries}] {type(exc).__name__}: {exc} "
                f"-> ngủ {delay:.1f}s"
            )
            sleep_fn(delay)

    assert last_exc is not None
    raise last_exc


def _mock_model_output(task: TaskSpec, rollout_idx: int) -> tuple[str, float]:
    """Sinh output giả lập có kiểm soát để test end-to-end pipeline offline (không gọi API)."""
    rng = random.Random(task.seed_public * 31 + rollout_idx * 17)
    latency = round(rng.uniform(0.05, 0.25), 3)

    # Tạo sự pha trộn tự nhiên theo template & rollout_idx để test cả:
    # - task có cả PASS & FAIL (cho DPO),
    # - duplicate SQL (test dedupe SFT),
    # - task toàn PASS / toàn FAIL,
    # - đa dạng fail_reason cho rejected_examples.jsonl.
    t_hash = sum(ord(ch) for ch in task.template_id) % 5

    if rollout_idx == 0:
        if t_hash == 0:
            # Template nhóm 0: rollout 0 trả đúng (có comment để test dedupe khi rollout 2 cũng trả đúng)
            return f"```sql\n-- Lời giải cho {task.task_id}\n{task.reference_sql}\n```", latency
        if t_hash == 1:
            # Nhóm 1: sai logic (wrong_result_snapshot_a hoặc db_diff_mismatch_a)
            if task.task_type == TaskType.SELECT.value:
                return "```sql\nSELECT warehouse_id, 0.0 FROM warehouses;\n```", latency
            return "```sql\nUPDATE orders SET status = 'cancelled' WHERE order_id = 'NON_EXISTENT';\n```", latency
        if t_hash == 2:
            # Nhóm 2: lỗi cú pháp SQL
            return "```sql\nSELEC * FORM missing_table;\n```", latency
        if t_hash == 3:
            # Nhóm 3: trả đúng reference_sql chuẩn
            return f"```sql\n{task.reference_sql}\n```", latency
        # Nhóm 4: vi phạm định dạng (2 khối SQL)
        return (
            f"Phương án 1:\n```sql\n{task.reference_sql}\n```\n"
            "Phương án 2:\n```sql\nSELECT 1;\n```"
        ), latency

    if rollout_idx == 1:
        if t_hash in (0, 1, 2):
            # Biến thể hợp lệ khác chữ hoa/thường keyword để kiểm tra dedupe
            variant_sql = task.reference_sql.replace("SELECT", "select").replace("FROM", "from")
            return f"Dưới đây là câu lệnh SQLite:\n```sql\n{variant_sql}\n```", latency
        if t_hash == 3:
            # Nhóm 3: rollout 1 trả đúng lặp lại y hệt để test dedupe
            return f"```sql\n{task.reference_sql}\n```", latency
        # Nhóm 4: không có khối ```sql
        return f"Câu lệnh gợi ý: {task.reference_sql}", latency

    if rollout_idx == 2:
        if t_hash in (0, 3):
            return f"```sql\n{task.reference_sql}\n```", latency
        if t_hash == 1:
            if task.task_type == TaskType.SELECT.value:
                return f"```sql\nDELETE FROM order_items;\n{task.reference_sql}\n```", latency
            return "```sql\nUPDATE inventory SET stock_qty = -10;\n```", latency
        if t_hash == 2:
            return "   ", latency
        return f"```sql\n{task.reference_sql}\n```", latency

    # rollout_idx >= 3
    if t_hash in (0, 1, 4):
        return f"```sql\n{task.reference_sql}\n```", latency
    if task.task_type == TaskType.SELECT.value:
        return "```sql\nSELECT warehouse_id, 1.0 FROM warehouses;\n```", latency
    return "```sql\nUPDATE products SET unit_price = 1.0 WHERE product_id = 'NONE';\n```", latency


def _resolve_output_path(config: dict[str, Any], mode: str, mock: bool, output_path: str | Path | None) -> Path:
    if output_path is not None:
        return Path(output_path)
    if mock:
        return Path(f"data/mock_{mode}_rollouts.jsonl")
    paths = config.get("paths", {})
    if mode == "pilot":
        return Path(paths.get("pilot_rollouts", "data/pilot_rollouts.jsonl"))
    return Path(paths.get("raw_rollouts", "data/raw_rollouts.jsonl"))


def _load_existing_records(path: Path) -> list[RolloutRecord]:
    records: list[RolloutRecord] = []
    if not path.exists():
        return records
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            records.append(RolloutRecord.from_dict(json.loads(line)))
    return records


def run_generation(
    tasks: list[TaskSpec],
    config: dict[str, Any],
    mode: str = "pilot",
    mock: bool = False,
    *,
    model_override: str | None = None,
    output_path: str | Path | None = None,
    resume: bool = False,
    check_models: bool = False,
    client: Any | None = None,
    sleep_fn: Any = time.sleep,
) -> list[RolloutRecord]:
    """Chạy sinh rollouts, chấm qua verifier active và ghi tuần tự từng dòng ra JSONL."""
    runs_cfg = config.get("runs", {})
    if mode not in runs_cfg:
        raise ValueError(f"Mode không hợp lệ: `{mode}`. Chọn một trong: {list(runs_cfg.keys())}")

    rollouts_per_task = int(runs_cfg[mode]["rollouts_per_task"])
    or_cfg = config.get("openrouter", {})
    temperature = float(or_cfg.get("temperature", 0.75))
    request_delay = float(or_cfg.get("request_delay_seconds", 1.5))
    active_version = str(config.get("verifier", {}).get("active_version", "v2"))
    verify_fn = verify_v2 if active_version == "v2" else verify_v1

    resolved_client = client
    if mock:
        model = model_override or f"mock/{or_cfg.get('primary_model', 'offline-sim')}"
    else:
        if resolved_client is None:
            api_key = _get_api_key()
            resolved_client = _make_client(
                api_key,
                base_url=str(or_cfg.get("base_url", "https://openrouter.ai/api/v1")),
                timeout_seconds=float(or_cfg.get("timeout_seconds", 60)),
            )
        if model_override:
            model = model_override
        elif check_models:
            model = select_available_model(config, client=resolved_client)
        else:
            model = str(or_cfg["primary_model"])

    out_path = _resolve_output_path(config, mode=mode, mock=mock, output_path=output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    existing_records: list[RolloutRecord] = []
    completed_keys: set[tuple[str, int]] = set()
    if resume and out_path.exists():
        existing_records = _load_existing_records(out_path)
        completed_keys = {(r.task_id, r.rollout_idx) for r in existing_records}
        print(f"[resume] Đã đọc {len(existing_records)} rollout có sẵn từ {out_path}")

    all_records: list[RolloutRecord] = list(existing_records)
    file_mode = "a" if (resume and out_path.exists()) else "w"
    total_planned = len(tasks) * rollouts_per_task
    done_idx = 0

    print(
        f"=== GENERATION START | mode={mode} | mock={mock} | model={model} "
        f"| tasks={len(tasks)} x {rollouts_per_task} = {total_planned} calls | out={out_path} ==="
    )

    with out_path.open(file_mode, encoding="utf-8") as f:
        for task in tasks:
            for r_idx in range(rollouts_per_task):
                done_idx += 1
                if (task.task_id, r_idx) in completed_keys:
                    print(f"[{done_idx}/{total_planned}] SKIP (resumed) {task.task_id} r={r_idx}")
                    continue

                ts_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if mock:
                    raw_output, latency = _mock_model_output(task, r_idx)
                    res = verify_fn(task, raw_output, config)
                    record = RolloutRecord(
                        task_id=task.task_id,
                        template_id=task.template_id,
                        task_type=task.task_type,
                        seed_public=task.seed_public,
                        seed_hidden=task.seed_hidden,
                        rollout_idx=r_idx,
                        model=model,
                        temperature=temperature,
                        prompt=task.prompt_vi,
                        raw_output=raw_output,
                        extracted_sql=res.extracted_sql,
                        verdict="PASS" if res.passed else "FAIL",
                        fail_reason=res.fail_reason,
                        detail=res.detail,
                        verifier_version=res.verifier_version,
                        latency_sec=latency,
                        timestamp_utc=ts_utc,
                    )
                else:
                    t0 = time.perf_counter()
                    try:
                        raw_output, latency = call_openrouter(
                            task.prompt_vi,
                            config,
                            model=model,
                            client=resolved_client,
                            sleep_fn=sleep_fn,
                        )
                        res = verify_fn(task, raw_output, config)
                        record = RolloutRecord(
                            task_id=task.task_id,
                            template_id=task.template_id,
                            task_type=task.task_type,
                            seed_public=task.seed_public,
                            seed_hidden=task.seed_hidden,
                            rollout_idx=r_idx,
                            model=model,
                            temperature=temperature,
                            prompt=task.prompt_vi,
                            raw_output=raw_output,
                            extracted_sql=res.extracted_sql,
                            verdict="PASS" if res.passed else "FAIL",
                            fail_reason=res.fail_reason,
                            detail=res.detail,
                            verifier_version=res.verifier_version,
                            latency_sec=latency,
                            timestamp_utc=ts_utc,
                        )
                    except AuthenticationError:
                        # Lỗi key sai/hết hạn thì dừng ngay thay vì ghi hàng loạt lỗi giống nhau
                        raise
                    except Exception as exc:
                        latency = round(time.perf_counter() - t0, 3)
                        record = RolloutRecord(
                            task_id=task.task_id,
                            template_id=task.template_id,
                            task_type=task.task_type,
                            seed_public=task.seed_public,
                            seed_hidden=task.seed_hidden,
                            rollout_idx=r_idx,
                            model=model,
                            temperature=temperature,
                            prompt=task.prompt_vi,
                            raw_output="",
                            extracted_sql=None,
                            verdict="FAIL",
                            fail_reason=FailReason.API_ERROR.value,
                            detail=f"{type(exc).__name__}: {exc}",
                            verifier_version=active_version,
                            latency_sec=latency,
                            timestamp_utc=ts_utc,
                        )

                # Ghi và flush ngay từng dòng để không mất dữ liệu nếu ngắt giữa chừng
                f.write(json.dumps(record.to_dict(), ensure_ascii=False) + "\n")
                f.flush()
                all_records.append(record)

                reason_lbl = f" ({record.fail_reason})" if record.fail_reason else ""
                print(
                    f"[{done_idx}/{total_planned}] {task.task_id} r={r_idx} "
                    f"-> {record.verdict}{reason_lbl} | {record.latency_sec:.2f}s"
                )

                if not mock and request_delay > 0 and done_idx < total_planned:
                    sleep_fn(request_delay)

    api_err_cnt = sum(1 for r in all_records if r.fail_reason == FailReason.API_ERROR.value)
    valid_cnt = len(all_records) - api_err_cnt
    pass_cnt = sum(1 for r in all_records if r.verdict == "PASS")
    pass_rate = (pass_cnt / valid_cnt) if valid_cnt else 0.0
    print(
        f"=== GENERATION DONE | total={len(all_records)} | valid={valid_cnt} "
        f"| api_errors={api_err_cnt} | PASS={pass_cnt}/{valid_cnt} ({pass_rate:.1%}) "
        f"| saved={out_path} ==="
    )
    if mode == "pilot" and valid_cnt > 0:
        if pass_rate > 0.85:
            print("[pilot advice] Pass rate > 85%: cân nhắc tăng độ khó hoặc đổi model nhỏ hơn.")
        elif pass_rate < 0.15:
            print("[pilot advice] Pass rate < 15%: kiểm tra phân bố fail_reason trước khi chạy main.")
        else:
            print("[pilot advice] Pass rate nằm trong vùng tốt để chạy main.")

    return all_records


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Sinh rollouts từ OpenRouter (hoặc --mock offline) và chấm bằng Verifier."
    )
    parser.add_argument(
        "--config",
        default="configs/experiment.json",
        help="Đường dẫn file cấu hình experiment JSON.",
    )
    parser.add_argument(
        "--mode",
        choices=("pilot", "main", "budget_safe_50rpd"),
        default="pilot",
        help="Preset chạy từ configs/experiment.json.",
    )
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Chạy chế độ giả lập offline (không gọi OpenRouter API, không tốn quota).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Ghi đè model ID OpenRouter (mặc định lấy openrouter.primary_model trong config).",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Đường dẫn file JSONL đầu ra tùy chỉnh.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Tiếp tục chạy các (task_id, rollout_idx) chưa có trong file JSONL đầu ra.",
    )
    parser.add_argument(
        "--check-models",
        action="store_true",
        help="Kiểm tra endpoint /models trước khi chạy để tự chọn model khả dụng trong danh sách config.",
    )
    parser.add_argument(
        "--list-free-models",
        action="store_true",
        help="Chỉ truy vấn danh sách model `:free` đang mở trên OpenRouter rồi thoát.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config)

    if args.list_free_models:
        api_key = _get_api_key()
        base_url = str(cfg.get("openrouter", {}).get("base_url", "https://openrouter.ai/api/v1"))
        models = list_free_models(api_key, base_url=base_url)
        print(f"Tìm thấy {len(models)} model `:free` trên OpenRouter:")
        for mid in models:
            print(f"  - {mid}")
        primary = cfg["openrouter"]["primary_model"]
        fallbacks = cfg["openrouter"].get("fallback_models", [])
        print("\nKiểm tra model trong configs/experiment.json:")
        for candidate in [primary, *fallbacks]:
            status = "AVAILABLE" if candidate in models else "NOT FOUND"
            print(f"  - {candidate}: {status}")
        return 0

    seeds = int(cfg["runs"][args.mode]["seeds_per_template"])
    tasks = build_tasks(cfg, seeds_per_template=seeds)
    run_generation(
        tasks=tasks,
        config=cfg,
        mode=args.mode,
        mock=args.mock,
        model_override=args.model,
        output_path=args.output,
        resume=args.resume,
        check_models=args.check_models,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
