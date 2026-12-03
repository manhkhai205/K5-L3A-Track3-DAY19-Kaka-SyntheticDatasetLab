# Team

LAB 19 · Dataset từ environment của bạn. Nhóm 1–3 người · 105 phút trong buổi · nộp 12:45–13:00.

Hai phần: **environment** (task + verifier) và **dataset** (sinh → chấm → lọc). Nộp ba thứ: code, dataset, README một trang. Cách chấm: [RUBRIC.md](RUBRIC.md).

## Thông tin nhóm

- Tên nhóm (`TenNhom`, không dấu, không khoảng trắng): `Kaka`
- Lớp: `L3A`
- Nơi nộp (repo, notebook hoặc thư mục; hình thức tự do, miễn người khác mở ra và hiểu được): https://github.com/manhkhai205/K5-L3A-Track3-DAY19-Kaka-SyntheticDatasetLab
- Task nhóm chọn: `SQLite Order & Warehouse Ops` — 9 template SQLite tiếng Việt (5 `SELECT` + 4 `MUTATION`), kiểm chứng bằng code trên 2 snapshot độc lập

## Thành viên

Họ tên đầy đủ và MSSV của mọi thành viên. Nhóm một người chỉ điền dòng 1; nhóm hai người để trống dòng 3.

Vai do nhóm tự chia theo hai phần của lab:

- **Environment:** task, `reset` / action / `step`, chỗ model làm việc.
- **Verifier:** code trả PASS hoặc FAIL kèm lý do, và một ca đã thử lừa verifier (kết quả, và cách vá nếu lách được).
- **Dataset và README:** số lượt sinh, số giữ, vài mẫu bị loại kèm lý do, giới hạn còn thiếu.

| STT | Họ và tên             | MSSV        | Vai                             |
| --- | --------------------- | ----------- | ------------------------------- |
| 1   | Nguyễn Viết Mạnh Khải | 2A202603664 | Environment & Verifier (Phần 1) |
| 2   | Vũ Đức Anh            | 2A202603573 | Dataset & README (Phần 2)       |

## Cá nhân

Mỗi thành viên tự viết một mục bên dưới (chép mẫu, đổi tiêu đề thành họ tên không dấu và MSSV, ví dụ `## NguyenVanAn-20241234`).

## VuDucAnh-2A202603573

### Phần việc phụ trách

Phần 2 (sinh, chấm, lọc dataset & thống kê báo cáo): `src/generator.py`, `src/stats.py`, `tests/test_gen_stats.py`, `SUBMISSION_README.md` và các artifact dữ liệu trong `data/` (`pilot_rollouts.jsonl`, `raw_rollouts.jsonl`, `dataset_sft.jsonl`, `dataset_dpo.jsonl`, `rejected_examples.jsonl`, `stats_summary.json`).

### Đóng góp cụ thể

- Xây dựng `src/generator.py` gọi OpenRouter qua `openai` SDK: `list_free_models()`, `select_available_model()`, `call_openrouter()` (truyền `extra_body={"reasoning": {"enabled": false}}`, retry/backoff cho `429`/`5xx`, dừng nhanh khi `401` hoặc hết hạn mức ngày `free-models-per-day`), hỗ trợ 3 preset (`pilot`, `main`, `budget_safe_50rpd`), chế độ `--mock`, ghi/flush ngay từng dòng JSONL và `--resume`.
- Xây dựng `src/stats.py`: `normalize_sql_for_dedupe()` (bỏ comment, gom khoảng trắng, lowercase SQL keyword, giữ nguyên chuỗi literal `'...'`), `build_datasets_and_stats()` xuất SFT/DPO/rejected/stats tái lập và `sample_for_manual_audit()` lấy mẫu phân tầng chấm tay đối chứng.
- Chạy live với `nvidia/nemotron-3.5-lightning:free` (`temperature=0.75`, `max_tokens=1536`, `reasoning.enabled=false`): Pilot 18 lượt đạt 12/18 PASS (`66.7%`), nối tiếp qua `--resume` theo preset `budget_safe_50rpd` thu được **36/36 lượt hợp lệ** (0 lỗi API, **22/36 PASS = 61.1%**). Lọc giữ **20 mẫu SFT** (từ 22 PASS gốc, loại 2 mẫu trùng SQL sau chuẩn hóa), ghép **6 cặp DPO** từ 6 task mixed và lưu **14 mẫu bị loại** kèm lý do (`syntax_error: 5`, `wrong_result_snapshot_a: 5`, `db_diff_mismatch_a: 3`, `wrong_result_snapshot_b: 1`).
- Chấm tay đối chứng 15 mẫu ngẫu nhiên (`seed=19`): đồng thuận **15/15 (100%)** với `verifier_v2`, ghi nhận ca `S4_monthly_running_total_seed1931` (`rollout=1`) làm tròn sớm trong CTE bị lệch `0.01` trên Snapshot B (`wrong_result_snapshot_b`) và ca `M3_prune_zero_stock_safe_seed1970` (`rollout=1`) tuy PASS đúng logic nhưng dư 2 `LEFT JOIN`.
- Có sử dụng AI coding assistant hỗ trợ viết code, kiểm thử và rà soát tài liệu (đã ghi rõ trong `SUBMISSION_README.md`); toàn bộ code, kết quả chạy live và chấm tay đối chứng đều được trực tiếp kiểm tra.

### Bằng chứng

- File code & báo cáo: `src/generator.py`, `src/stats.py`, `tests/test_gen_stats.py`, `SUBMISSION_README.md`.
- File dữ liệu & thống kê: `data/pilot_rollouts.jsonl`, `data/raw_rollouts.jsonl`, `data/dataset_sft.jsonl`, `data/dataset_dpo.jsonl`, `data/rejected_examples.jsonl`, `data/stats_summary.json`.
- Lệnh kiểm chứng tái lập (không cần gọi lại API):
  - `python -m pytest -v` (14/14 tests pass)
  - `python -m src.stats --sample-audit 15 --audit-seed 19` (tính lại chính xác 36 lượt sinh, 22 PASS / 20 SFT sau dedupe, 6 cặp DPO, 14 mẫu bị loại và in lại đúng 15 mẫu chấm tay).
- Phần thu gọn / chưa chạy: do key OpenRouter ở gói miễn phí (`is_free_tier = True`, giới hạn 50 requests/ngày), đã dùng preset dự phòng `budget_safe_50rpd` (36 lượt trên 18 task, đủ cả 9 template × 2 seed × 2 lượt) thay cho `main` (108 lượt), và template `M1_cancel_overdue_restock` đạt `0/4 PASS` ở lần chạy này (đã ghi rõ trong `SUBMISSION_README.md`).

## NguyenVietManhKhai-2A202603664

### Phần việc phụ trách

Phần 1 (Environment, 9 Task Templates, Verifier v1/v2, Red-team & chốt cấu hình model): `src/schema.py`, `src/tasks.py`, `src/verifier.py`, `src/redteam.py`, `tests/test_env_verifier.py`, `data/redteam_report.json`, cùng các file khung chung `src/contracts.py`, `configs/experiment.json`, `docs/SPEC.md`, `docs/TASK_SPLIT.md`.

### Đóng góp cụ thể

- Thiết kế cấu trúc repo, data contracts (`src/contracts.py`) và schema 5 bảng SQLite (`warehouses`, `products`, `inventory`, `orders`, `order_items`) trong `src/schema.py` với `init_db(seed, hidden=...)` sinh Snapshot A (`5` kho, `20` SP) và Snapshot B ẩn (`6` kho, `24` SP) có các ca biên (kho `0.0` doanh thu, `NULL` ở `shipped_date`, đồng hạng Top-K, thiếu dòng `inventory`, lệch `unit_price_at_order`, VIP/non-VIP) kèm `dump_db_state()` và `check_invariants()`.
- Cài đặt 9 template SQLite tiếng Việt tham số hóa theo `seed` trong `src/tasks.py` (5 `SELECT`: `S1`–`S5`; 4 `MUTATION`: `M1`–`M4`) và `verify_all_references()` kiểm chứng `9/9` (`pilot`) và `27/27` (`main`) đạt 100% PASS trên cả Snapshot A và B.
- Cài đặt `src/verifier.py` (`extract_sql`, `verify_v1`, `verify_v2`) với kiểm tra duy nhất 1 khối SQL, chạy trên cả 2 snapshot A/B, giới hạn VM SQLite `1,000,000` bước (`set_progress_handler`) chống timeout, `set_authorizer` read-only + đối chiếu state DB cho `SELECT`, full 5-table DB diff + `check_invariants()` cho `MUTATION`, bỏ qua alias cột và chuẩn hóa float 2 chữ số thập phân.
- Cài đặt và chạy bộ 6 ca red-team (`RT1`–`RT6`) trong `src/redteam.py`: `verify_v1` khớp `1/6` (4 exploit lọt qua, 1 mẫu hợp lệ bị loại oan) so với `verify_v2` đạt `6/6`, lưu tại `data/redteam_report.json`.
- Quét `/models` trên OpenRouter và benchmark thực tế 3 model `:free` (`liquid/lfm-3-1.7b:free`, `google/gemma-4-26b-a4b-it:free`, `nvidia/nemotron-3.5-lightning:free`) trên 3 task mẫu (`S2`, `S5`, `M1`), chốt `nvidia/nemotron-3.5-lightning:free` (`1/3 PASS`, latency trung bình `1.85s`, `reasoning.enabled=false`, `max_tokens=1536`) vào `configs/experiment.json` và `docs/SPEC.md`.
- Có sử dụng AI coding assistant hỗ trợ thiết kế, cài đặt, kiểm thử và rà soát tài liệu (đã ghi rõ trong `README.md`); toàn bộ logic environment, verifier, ca red-team và kết quả kiểm chứng đều do cá nhân trực tiếp đọc hiểu, chạy thử và chịu trách nhiệm.

### Bằng chứng

- Commit & file code: `a81daea`, `401606e`, `c0f122f` (`src/schema.py`, `src/tasks.py`, `src/verifier.py`, `src/redteam.py`, `tests/test_env_verifier.py`, `data/redteam_report.json`, `configs/experiment.json`, `docs/SPEC.md`).
- Lệnh kiểm chứng tái lập (không cần gọi lại API):
  - `python -m src.tasks` (`9/9` pilot và `27/27` main đạt `verify_all_references = True`)
  - `python -m src.redteam` (`v1=1/6` với `leaks=4, fn=1` vs `v2=6/6`, xuất `data/redteam_report.json`)
  - `python -m pytest -v` (`14/14` tests pass)
- Ghi nhận giới hạn / phần thu gọn: Verifier v2 kiểm tra theo kết quả cuối (outcome-based) trên 2 snapshot; lượt chạy chính thu gọn sang `budget_safe_50rpd` (36 lượt) do hạn mức 50 RPD free-tier của OpenRouter và `M1_cancel_overdue_restock` đạt `0/4` với model đã chọn (đã ghi rõ trong `README.md`).
