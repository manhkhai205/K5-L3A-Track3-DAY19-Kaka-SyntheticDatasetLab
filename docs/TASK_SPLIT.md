# Phân chia công việc & Kế hoạch thực hiện (`@manhkhai205` & `@ducanh005`)

> **Mục tiêu:** Hai thành viên làm việc song song trên hai nhóm file tách biệt hoàn toàn (0% conflict khi merge), giao tiếp qua interface chuẩn trong [`src/contracts.py`](../src/contracts.py) và cấu hình chung tại [`configs/experiment.json`](../configs/experiment.json).

---

## 1. Bảng Ownership theo file

| File / Thư mục | Chủ sở hữu | Nhánh Git | Mô tả trách nhiệm |
|---|---|---|---|
| `configs/experiment.json`, `src/contracts.py`, `.env.example`, `requirements.txt` | **Dùng chung (đã khóa)** | `main` | Schema dữ liệu (`TaskSpec`, `VerifyResult`, `RolloutRecord`, `RedTeamCase`, `FailReason`), system prompt, cấu hình model & đường dẫn. |
| `src/schema.py` | **`@manhkhai205`** | `feat/env-verifier` | DDL 5 bảng SQLite, hàm `init_db(seed, hidden=...)` sinh Snapshot A & B (cấy ca biên `NULL`, kho 0đ, đồng hạng), `get_sample_rows_text`, `dump_db_state`, `check_invariants`. |
| `src/tasks.py` | **`@manhkhai205`** | `feat/env-verifier` | 9 template (`S1`–`S5` SELECT và `M1`–`M4` MUTATION), sinh `TaskSpec` theo seed, `verify_all_references()` kiểm tra 100% `reference_sql` PASS trên A & B. |
| `src/verifier.py` | **`@manhkhai205`** | `feat/env-verifier` | `extract_sql`, `verify_v1` (lỏng có chủ đích), `verify_v2` (chặt: single SQL block, 2 snapshot, read-only guard, full 5-table DB diff, invariants, progress handler timeout). |
| `src/redteam.py` | **`@manhkhai205`** | `feat/env-verifier` | 6 ca exploit trong `build_redteam_cases()`, `run_redteam_suite()` chạy đối chiếu v1 vs v2 và xuất `data/redteam_report.json`. |
| `src/generator.py` | **`@ducanh005`** | `feat/gen-stats` | Kết nối OpenRouter qua `openai` SDK, `list_free_models()`, `call_openrouter()` có retry/backoff xử lý `429`, `run_generation()` hỗ trợ `--mock`, `pilot`, `main`, `budget_safe_50rpd`. |
| `src/stats.py` | **`@ducanh005`** | `feat/gen-stats` | `normalize_sql_for_dedupe()`, `build_datasets_and_stats()` tạo `dataset_sft.jsonl`, `dataset_dpo.jsonl`, `rejected_examples.jsonl`, `stats_summary.json` và in bảng thống kê tái lập được. |
| `SUBMISSION_README.md` (và thay vào `README.md` lúc nộp) | **`@ducanh005` chủ trì + cả hai rà soát** | `feat/gen-stats` / `main` | Điền số liệu thật từ `stats_summary.json` & `redteam_report.json`, tổng hợp kết quả chấm tay 10–15 mẫu, ghi giới hạn và công cụ sử dụng. |
| `README.md`, `RUBRIC.md`, `guide/`, `assets/` | **Không sửa trong lúc code** | `main` | Giữ nguyên tài liệu đề bài gốc cho đến bước chốt nộp bài cuối cùng (khi nộp copy `SUBMISSION_README.md` sang `README.md`). |

---

## 2. Checklist chi tiết & Tiêu chí hoàn thành (DoD)

### Phần của `@manhkhai205` — Environment, Verifier & Red-team (`feat/env-verifier`)
Gắn trực tiếp với tiêu chí **Verifier** và **Tự thử lừa** trong `RUBRIC.md`:
- [ ] **`src/schema.py`**:
  - Viết DDL chuẩn 5 bảng (`warehouses`, `products`, `inventory`, `orders`, `order_items`).
  - `init_db(seed, hidden=False)`: sinh dữ liệu nhất quán theo `seed`, đảm bảo Snapshot B (`hidden=True`) có đủ ca biên (`shipped_date IS NULL`, kho chưa từng có đơn `completed`, sản phẩm chưa có dòng trong `inventory`, giá `unit_price_at_order != unit_price`, đồng hạng).
  - `dump_db_state(conn)`: trả về snapshot đầy đủ cả 5 bảng đã sort ổn định để diff chính xác.
  - `check_invariants(conn)`: kiểm tra `stock_qty >= 0`, `discount_pct` trong `[0, 100]`, `unit_price > 0`, `PRAGMA integrity_check`, `PRAGMA foreign_key_check`.
- [ ] **`src/tasks.py`**:
  - Cài đặt đủ 5 template `SELECT` (`S1`–`S5`) và 4 template `MUTATION` (`M1`–`M4`) theo đúng đặc tả trong [`docs/SPEC.md`](SPEC.md).
  - Prompt tiếng Việt rõ tên bảng, tên cột, định dạng ngày, quy tắc đồng hạng/làm tròn, kèm `get_sample_rows_text()` từ Snapshot A và `SYSTEM_PROMPT_VI`.
  - `verify_all_references()`: chạy kiểm tra 100% task sinh ra cho `pilot` (9 task) và `main` (27 task) đều `PASS` trên cả Snapshot A và B, không task nào cho bảng rỗng hoặc không làm đổi DB (với MUTATION).
- [ ] **`src/verifier.py`**:
  - `extract_sql()`: hỗ trợ strict single SQL block cho v2 (phân biệt `empty_output`, `no_sql_block`, `multiple_sql_blocks`).
  - `verify_v1()`: phiên bản đầu chỉ kiểm Snapshot A, lấy khối SQL đầu tiên, so khớp đơn giản.
  - `verify_v2()`: kiểm tra đủ 2 snapshot, `set_progress_handler` chống treo, `read_only_violation` cho SELECT, full 5-table DB diff + `check_invariants` cho MUTATION, chuẩn hóa float và bỏ qua alias cột.
- [ ] **`src/redteam.py`**:
  - Cài đặt đủ 6 ca Red-team (`RT1`–`RT6`) và chạy `run_redteam_suite(config)` xuất bảng đối chiếu v1 vs v2 + lưu `data/redteam_report.json`.

### Phần của `@ducanh005` — Generator, Lọc Dataset & Báo cáo (`feat/gen-stats`)
Gắn trực tiếp với tiêu chí **Số liệu** và **Ý tưởng & giới hạn** trong `RUBRIC.md`:
- [ ] **Chuẩn bị độc lập trước khi merge (`--mock`):**
  - Tạo 2–3 `TaskSpec` giả lập đúng schema `src/contracts.py` ngay trong test/main của `generator.py` để code và test song song mà **không cần đợi `@manhkhai205` xong `tasks.py`/`verifier.py`**.
- [ ] **`src/generator.py`**:
  - `list_free_models()`: gọi API `/models` của OpenRouter kiểm tra danh sách model `:free` đang hoạt động thực tế.
  - `call_openrouter()`: dùng `openai.OpenAI(base_url=...)`, có `timeout`, `max_retries` + exponential backoff cho HTTP `429`/`5xx`, `request_delay_seconds` giữa các call.
  - `run_generation()`: hỗ trợ 3 chế độ `pilot` (18 calls), `main` (108 calls), `budget_safe_50rpd` (36 calls) và cờ `mock=True` để test pipeline end-to-end không tốn quota. Ghi tuần tự từng dòng `RolloutRecord` ngay sau mỗi call (flush file ngay để không mất dữ liệu nếu đứt mạng/hết quota giữa chừng).
- [ ] **`src/stats.py`**:
  - `normalize_sql_for_dedupe()`: bỏ comment, chuẩn hóa khoảng trắng, lowercase keyword SQL (giữ nguyên literal trong `'...'`).
  - `build_datasets_and_stats()`: đọc `raw_rollouts.jsonl`, tính chính xác các số liệu (tổng task, tổng lượt, số lỗi API, PASS/FAIL tổng và theo từng template, phân bố `fail_reason`, số task có ít nhất 1 PASS, số task có cả PASS & FAIL, số task toàn FAIL/toàn PASS, số mẫu SFT trước & sau dedupe, số cặp DPO).
  - Xuất đủ 4 artifact dữ liệu: `dataset_sft.jsonl`, `dataset_dpo.jsonl`, `rejected_examples.jsonl`, `stats_summary.json`.
- [ ] **Chấm tay đối chứng & hoàn thiện `SUBMISSION_README.md`**:
  - Lấy ngẫu nhiên 10–15 mẫu từ `raw_rollouts.jsonl` (gồm cả `PASS` và `FAIL`), tự đọc SQL và đối chiếu độ đồng thuận với `verifier_v2`.
  - Điền toàn bộ số liệu thật vào `SUBMISSION_README.md` (ghi rõ giới hạn, bất kỳ phần nào không chạy hết nếu có, và dòng ghi nhận AI coding assistant).

---

## 3. Lộ trình đồng bộ 3 mốc (hạn nộp 23:59)

| Mốc thời gian | Hoạt động đồng bộ | Kết quả cần đạt |
|---|---|---|
| **Sync 1 (trước 17:00)** | `@manhkhai205` đẩy `feat/env-verifier`; `@ducanh005` đẩy `feat/gen-stats` | - `verify_all_references()` đạt 100% PASS trên 27 task.<br>- `redteam.py` xuất `data/redteam_report.json` cho thấy v1 lọt lỗi và v2 chặn đúng.<br>- `generator.py --mock` + `stats.py` chạy thông từ đầu tới cuối; API key OpenRouter đã verify gọi được model `:free`. |
| **Sync 2 (19:30–21:00)** | Merge 2 nhánh vào `main`, chạy **Pilot** (18 calls) → đánh giá → chạy **Main** | - Kiểm tra pass rate $p$ ở Pilot (nếu $p > 0.85$ hoặc $p < 0.15$ thì chỉnh nhanh trước khi chạy Main).<br>- Chạy Main Run (108 calls, hoặc `budget_safe_50rpd` 36 calls nếu gặp giới hạn 50 RPD), xuất đủ 4 file JSONL và `stats_summary.json`. |
| **Sync 3 (21:30–23:30, chừa buffer trước 23:59)** | Rà soát & Nộp bài | - Cả 2 cùng chấm tay nhanh 10–15 mẫu kiểm tra verifier.<br>- Cập nhật số liệu thật vào `SUBMISSION_README.md` → chép đè sang `README.md`.<br>- Chạy lại lệnh kiểm tra tái lập (`stats.py`, `redteam.py`), kiểm tra `git status` không sót key `.env`, push lên GitHub `main`. |

---

## 4. Quy tắc Git chống conflict

1. Tạo nhánh riêng ngay khi bắt đầu:
   - `@manhkhai205`: `git checkout -b feat/env-verifier`
   - `@ducanh005`: `git checkout -b feat/gen-stats`
2. **Tuyệt đối không sửa file thuộc cột ownership của người kia.**
3. Hai file dùng chung `configs/experiment.json` và `src/contracts.py` đã khóa trước khi tách nhánh. Nếu bắt buộc phải thêm trường hoặc đổi kiểu dữ liệu trong `contracts.py`, người sửa phải nhắn thống nhất với người còn lại trước khi commit.
4. Không bao giờ commit file `.env` chứa `OPENROUTER_API_KEY` thật (đã được `.gitignore` chặn).
5. Luôn lưu kết quả trung gian của lần chạy API ngay theo từng dòng vào `data/` để dù bị ngắt quota giữa chừng vẫn có dữ liệu thật để thống kê và nộp bài.
