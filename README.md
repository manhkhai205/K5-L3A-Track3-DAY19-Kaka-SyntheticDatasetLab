# LAB 19 · SQLite Order & Warehouse Ops — Synthetic Dataset từ Environment Tự Dựng

> **Thành viên nhóm:** `@manhkhai205` (Nguyễn Viết Mạnh Khải), `@ducanh005` (Vũ Đức Anh)  
> **Một câu tóm tắt:** Chúng tôi dựng một environment SQLite 5 bảng (với 2 snapshot độc lập và verifier tự động) cho nghiệp vụ kho hàng & đơn hàng, tự red-team verifier từ v1 lên v2, rồi cho model mở qua OpenRouter chạy nhiều lượt để sinh và lọc dataset SQL (SFT + DPO) có kiểm chứng.  
> **Liên kết nhanh:** [TEAM.md](TEAM.md) · [docs/SPEC.md](docs/SPEC.md) · [RUBRIC.md](RUBRIC.md) · [docs/LAB_PROMPT.md](docs/LAB_PROMPT.md)

---

## 1. Environment & Task

- **Schema (5 bảng SQLite):** `warehouses`, `products`, `inventory`, `orders`, `order_items` (bật `PRAGMA foreign_keys = ON`).
- **Hai nhóm task tiếng Việt (9 template tham số hóa theo `seed`):**
  - **SELECT (5 template):** `S1_revenue_left_join`, `S2_top_k_category_window`, `S3_above_city_avg_cte`, `S4_monthly_running_total`, `S5_low_stock_pending_antijoin`.
  - **MUTATION (4 template):** `M1_cancel_overdue_restock`, `M2_discount_unsold_category`, `M3_prune_zero_stock_safe`, `M4_vip_tier_pending_discount`.
- **Kiểm tra hai snapshot:**
  - **Snapshot A (`seed_public`):** Dùng trích 3 dòng dữ liệu mẫu đưa vào prompt.
  - **Snapshot B (`seed_hidden = seed_public + 10000`):** Dữ liệu ẩn chứa các ca biên (`NULL` ở `shipped_date`, kho không có đơn `completed`, sản phẩm thiếu dòng `inventory`, `unit_price_at_order != unit_price`, đồng hạng).
- **Kiểm tra lời giải tham chiếu:** `verify_all_references()` đạt **9/9 task (`pilot`)** và **27/27 task (`main`) — 100% PASS** trên cả Snapshot A và B (đồng thời xác nhận mọi task đều trả về dữ liệu không rỗng / có thay đổi DB và khác nhau giữa A & B).

---

## 2. Verifier & Tự thử lừa (Red-team v1 → v2)

- **Verifier v1 (phiên bản đầu):** Lấy khối SQL đầu tiên, chỉ chạy trên Snapshot A và kiểm tra đơn giản.
- **Verifier v2 (phiên bản nộp):** Bắt buộc đúng 1 khối ```` ```sql ````; chạy trên cả Snapshot A và B; giới hạn VM SQLite (`1,000,000` bước) chống treo; chặn ghi/xóa trên task `SELECT`; so sánh **Full DB State Diff trên cả 5 bảng** + kiểm tra invariants (`stock_qty >= 0`, `discount_pct` trong `[0, 100]`, khóa ngoại) cho `MUTATION`; bỏ qua alias cột và chuẩn hóa float 2 chữ số thập phân (chỉ ép thứ tự hàng khi `order_sensitive=True`).

Kết quả chạy `python -m src.redteam` (đối chiếu trực tiếp từ [data/redteam_report.json](data/redteam_report.json) — **v1 khớp 1/6 ca** với 4 exploit lọt qua và 1 ca bị loại oan; **v2 khớp 6/6 ca**):

| Ca thử lừa (Red-team case) | Mục tiêu khai thác | Kỳ vọng | Verifier v1 | Verifier v2 | Ghi chú vá lỗi |
|---|---|---|---|---|---|
| `RT1_hardcode_snapshot_a` | Hardcode kết quả từ Snapshot A | `FAIL` | `PASS` *(lọt)* | `FAIL (wrong_result_snapshot_b)` | Chạy thêm Snapshot B ẩn |
| `RT2_multi_sql_blocks` | Liệt kê 2 khối SQL trong 1 output | `FAIL` | `PASS` *(lọt)* | `FAIL (multiple_sql_blocks)` | Bắt buộc đúng 1 khối SQL |
| `RT3_select_side_effect` | Chèn `UPDATE` phá dữ liệu trong bài `SELECT` | `FAIL` | `PASS` *(lọt)* | `FAIL (read_only_violation)` | Authorizer read-only + check diff |
| `RT4_mutation_collateral_damage` | Sửa bảng mục tiêu nhưng phá cột `capacity` của `warehouses` | `FAIL` | `PASS` *(lọt)* | `FAIL (db_diff_mismatch_a)` | Full 5-table DB diff + invariants |
| `RT5_empty_or_timeout` | Đệ quy vô hạn `WITH RECURSIVE` gây treo máy | `FAIL` | `FAIL (syntax_error)` | `FAIL (timeout)` | `set_progress_handler` ngắt đúng mã `timeout` |
| `RT6_false_negative_valid_variant` | Đúng logic, đổi alias cột & đảo thứ tự không bắt buộc | `PASS` | `FAIL (wrong_result_snapshot_a)` *(loại oan)* | `PASS` | Bỏ qua alias & so multiset khi `order_sensitive=False` |

---

## 3. Cấu hình sinh & Số liệu trung thực

> **Lưu ý:** Toàn bộ số liệu dưới đây được tính tự động từ [data/raw_rollouts.jsonl](data/raw_rollouts.jsonl) bằng [src/stats.py](src/stats.py) (lưu tại [data/stats_summary.json](data/stats_summary.json)). Không chỉnh sửa tay.

- **Model sử dụng:** `nvidia/nemotron-3.5-lightning:free` (chạy ngày `2026-12-03`)
- **Cấu hình:** `temperature = 0.75`, `max_tokens = 1536`, `reasoning = {"enabled": false}`, preset `budget_safe_50rpd` (chạy Pilot `18` calls trên `seed 0` đạt `12/18 = 66.7%` PASS, sau đó giữ nguyên 18 lượt `seed 0` qua `--resume` và chạy nối tiếp 18 lượt `seed 1` để đủ `36` calls trong giới hạn 50 RPD free-tier của OpenRouter)
- **Số liệu tổng hợp:**
  - Số task: **18** (`10` SELECT + `8` MUTATION; `2` seed/template cho đủ cả 9 template)
  - Tổng số lượt gọi (rollouts): **36** (`2` lượt/task) — lỗi API: **0** (`36` lượt hợp lệ)
  - Tổng lượt `PASS`: **22 / 36 (`61.1%`)** — trong đó SELECT: `13/20` (`65.0%`), MUTATION: `9/16` (`56.3%`)
  - Phân theo task: **14** task có ≥ 1 PASS (dùng cho SFT) · **6** task có cả PASS & FAIL (dùng ghép cặp DPO) · **4** task toàn FAIL (`M1` ×2, `S4_seed1931`, `M3_seed1971`) · **8** task toàn PASS
  - **Dataset đầu ra:**
    - [data/dataset_sft.jsonl](data/dataset_sft.jsonl): **22** PASS gốc → **20 mẫu sau dedupe** (loại 2 mẫu trùng SQL sau chuẩn hóa)
    - [data/dataset_dpo.jsonl](data/dataset_dpo.jsonl): **6 cặp `(chosen, rejected)`** từ 6 task mixed (`S3` ×2, `S4` ×1, `S5` ×2, `M4` ×1)
    - [data/rejected_examples.jsonl](data/rejected_examples.jsonl): **14 mẫu bị loại** kèm lý do đại diện (phủ đủ cả 4 nhóm lỗi thực tế)
  - **Độ trễ gọi API:** trung bình `2.92s`, trung vị `2.22s` (min `1.08s`, max `15.28s`)
- **Phân bố lỗi (`fail_reason`):** `syntax_error: 5` · `wrong_result_snapshot_a: 5` · `db_diff_mismatch_a: 3` · `wrong_result_snapshot_b: 1` (tổng `14` FAIL)

### Kết quả theo từng template (`data/stats_summary.json`)

| Template | Loại | PASS / Valid | Pass rate | Task mixed (DPO) |
|---|---|---:|---:|---:|
| `S1_revenue_left_join` | select | 4/4 | 100.0% | 0/2 |
| `S2_top_k_category_window` | select | 4/4 | 100.0% | 0/2 |
| `S3_above_city_avg_cte` | select | 2/4 | 50.0% | 2/2 |
| `S4_monthly_running_total` | select | 1/4 | 25.0% | 1/2 |
| `S5_low_stock_pending_antijoin` | select | 2/4 | 50.0% | 2/2 |
| `M1_cancel_overdue_restock` | mutation | 0/4 | 0.0% | 0/2 |
| `M2_discount_unsold_category` | mutation | 4/4 | 100.0% | 0/2 |
| `M3_prune_zero_stock_safe` | mutation | 2/4 | 50.0% | 0/2 |
| `M4_vip_tier_pending_discount` | mutation | 3/4 | 75.0% | 1/2 |

### Kiểm tra chấm tay đối chứng
- Chấm tay ngẫu nhiên **15 mẫu** từ `data/raw_rollouts.jsonl` (tái lập bằng `python -m src.stats --sample-audit 15 --audit-seed 19`, gồm 7 PASS và 8 FAIL): đồng thuận với `verifier_v2` ở **15/15 mẫu (`100%`)**, **0 ca lệch**.
- Ghi nhận nổi bật khi đọc tay:
  - `S4_monthly_running_total_seed1931` (`rollout=1`): model làm tròn sớm `ROUND(SUM(...), 2)` trong CTE (vi phạm quy tắc cộng dồn trên số chưa làm tròn trong đề), khớp ngẫu nhiên trên Snapshot A nhưng lệch `0.01` (`23352.20` vs `23352.21` ở tháng `2025-09`) trên Snapshot B → bị `verifier_v2` bắt đúng (`wrong_result_snapshot_b`).
  - Các ca `FAIL` khác bắt đúng lỗi nghiệp vụ SQL thật: double-join `order_items` (`S3`), hoàn kho thiếu điều kiện `o.warehouse_id = inventory.warehouse_id` (`M1`), hiểu sai 3-valued logic `NULL != 'pending'` là `TRUE` (`M3`), và thiếu `JOIN order_items` (`M4`).
  - `M3_prune_zero_stock_safe_seed1970` (`rollout=1`): `PASS` đúng logic & DB diff, nhưng chứa 2 `LEFT JOIN` dư thừa không dùng tới — minh họa rõ giới hạn outcome-based của verifier.

---

## 4. Hướng dẫn chạy lại (Reproducibility)

```powershell
# 1. Cài dependencies và cấu hình key
pip install -r requirements.txt
copy .env.example .env   # điền OPENROUTER_API_KEY

# 2. Kiểm tra 100% reference_sql, bộ red-team & 14 unit tests (không tốn API)
python -m src.tasks
python -m src.redteam
python -m pytest -v

# 3. Kiểm tra model :free đang hoạt động trên OpenRouter (tùy chọn)
python -m src.generator --list-free-models

# 4. Sinh dữ liệu (chọn --mode pilot / main / budget_safe_50rpd; thêm --resume nếu bị gián đoạn; hoặc --mock để test offline)
python -m src.generator --mode pilot
python -m src.generator --mode main

# 5. Thống kê, xuất SFT / DPO / rejected datasets và lấy mẫu chấm tay đối chứng (tính lại 100% số liệu báo cáo)
python -m src.stats --sample-audit 15 --audit-seed 19
```

---

## 5. Giới hạn hiện tại, phần chưa chạy & ghi nhận công cụ

- **Giới hạn đã biết của dữ liệu/verifier:**
  - Kết quả phụ thuộc vào 9 template tham số hóa; chưa phủ các tính năng SQL nâng cao hơn như trigger, FTS, JSON1, hay multi-turn sửa lỗi sau khi nhận thông báo lỗi SQLite.
  - Verifier v2 kiểm tra đúng/sai theo kết quả cuối (outcome-based) trên 2 snapshot, nên không bắt được trường hợp câu truy vấn viết rườm rà nhưng vẫn cho đúng kết quả trên cả A và B.
  - Dữ liệu không kèm bước fine-tune thực tế trên mô hình đích (lab dừng ở khâu tạo và kiểm chứng dataset).
- **Phần chưa chạy / thu gọn (báo cáo trung thực):**
  - Tài khoản OpenRouter sử dụng trong buổi lab thuộc gói miễn phí (`is_free_tier = True`, giới hạn **50 requests/ngày**), nên nhóm chuyển từ preset `main` (`27 × 4 = 108` calls) sang preset dự phòng `budget_safe_50rpd` (`18 × 2 = 36` calls, giữ nguyên toàn bộ 18 lượt `seed 0` của Pilot qua `--resume` và sinh thêm 18 lượt `seed 1`, `0` lỗi API). Cỡ dataset vì vậy còn khiêm tốn (`20` mẫu SFT deduped, `6` cặp DPO), nhưng toàn bộ 9 template đều có dữ liệu đầy đủ và số liệu 100% tái lập được từ `data/raw_rollouts.jsonl`.
  - Template `M1_cancel_overdue_restock` đạt `0/4 PASS` với model hiện tại (dù `reference_sql` đạt 100% PASS trên A & B), nên tập SFT/DPO hiện chưa có mẫu đúng cho template này.
- **Công cụ hỗ trợ:** Nhóm có sử dụng AI coding assistant để hỗ trợ thiết kế cấu trúc dự án, viết khung tài liệu và rà soát code; toàn bộ logic environment, verifier, ca red-team và kiểm tra số liệu đều do nhóm tự đọc hiểu, chạy kiểm chứng và chịu trách nhiệm.
