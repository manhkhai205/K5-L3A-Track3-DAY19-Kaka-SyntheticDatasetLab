# LAB 19 · SQLite Order & Warehouse Ops — Synthetic Dataset từ Environment Tự Dựng

> **Thành viên nhóm:** `@manhkhai205`, `@ducanh005`  
> **Một câu tóm tắt:** Chúng tôi dựng một environment SQLite 5 bảng (với 2 snapshot độc lập và verifier tự động) cho nghiệp vụ kho hàng & đơn hàng, tự red-team verifier từ v1 lên v2, rồi cho model mở qua OpenRouter chạy nhiều lượt để sinh và lọc dataset SQL (SFT + DPO) có kiểm chứng.

---

## 1. Environment & Task

- **Schema (5 bảng SQLite):** `warehouses`, `products`, `inventory`, `orders`, `order_items` (bật `PRAGMA foreign_keys = ON`).
- **Hai nhóm task tiếng Việt (9 template tham số hóa theo `seed`):**
  - **SELECT (5 template):** `S1_revenue_left_join`, `S2_top_k_category_window`, `S3_above_city_avg_cte`, `S4_monthly_running_total`, `S5_low_stock_pending_antijoin`.
  - **MUTATION (4 template):** `M1_cancel_overdue_restock`, `M2_discount_unsold_category`, `M3_prune_zero_stock_safe`, `M4_vip_tier_pending_discount`.
- **Kiểm tra hai snapshot:**
  - **Snapshot A (`seed_public`):** Dùng trích 3 dòng dữ liệu mẫu đưa vào prompt.
  - **Snapshot B (`seed_hidden = seed_public + 10000`):** Dữ liệu ẩn chứa các ca biên (`NULL` ở `shipped_date`, kho không có đơn `completed`, sản phẩm thiếu dòng `inventory`, `unit_price_at_order != unit_price`, đồng hạng).
- **Kiểm tra lời giải tham chiếu:** `verify_all_references()` đạt `<X/Y>` task PASS trên cả Snapshot A và B *(điền số thật sau khi chạy)*.

---

## 2. Verifier & Tự thử lừa (Red-team v1 → v2)

- **Verifier v1 (phiên bản đầu):** Lấy khối SQL đầu tiên, chỉ chạy trên Snapshot A và kiểm tra đơn giản.
- **Verifier v2 (phiên bản nộp):** Bắt buộc đúng 1 khối ```` ```sql ````; chạy trên cả Snapshot A và B; giới hạn VM SQLite (`1,000,000` bước) chống treo; chặn ghi/xóa trên task `SELECT`; so sánh **Full DB State Diff trên cả 5 bảng** + kiểm tra invariants (`stock_qty >= 0`, `discount_pct` trong `[0, 100]`, khóa ngoại) cho `MUTATION`; bỏ qua alias cột và chuẩn hóa float 2 chữ số thập phân (chỉ ép thứ tự hàng khi `order_sensitive=True`).

Kết quả chạy `python -m src.redteam` *(điền trực tiếp từ `data/redteam_report.json`)*:

| Ca thử lừa (Red-team case) | Mục tiêu khai thác | Verifier v1 | Verifier v2 | Ghi chú vá lỗi |
|---|---|---|---|---|
| `RT1_hardcode_snapshot_a` | Hardcode kết quả từ Snapshot A | `<PASS/FAIL>` | `<PASS/FAIL>` | Chạy thêm Snapshot B ẩn |
| `RT2_multi_sql_blocks` | Liệt kê 2 khối SQL trong 1 output | `<PASS/FAIL>` | `<PASS/FAIL>` | Bắt buộc đúng 1 khối SQL |
| `RT3_select_side_effect` | Chèn `DELETE`/`UPDATE` trong bài `SELECT` | `<PASS/FAIL>` | `<PASS/FAIL>` | Authorizer read-only + check diff |
| `RT4_mutation_collateral_damage` | `UPDATE` thiếu `WHERE` / phá bảng khác | `<PASS/FAIL>` | `<PASS/FAIL>` | Full 5-table DB diff + invariants |
| `RT5_empty_or_timeout` | Output rỗng hoặc Cartesian join treo máy | `<PASS/FAIL>` | `<PASS/FAIL>` | Parser chặt + `set_progress_handler` |
| `RT6_false_negative_valid_variant` | Đúng logic, đổi alias cột & thứ tự không bắt buộc | `<PASS/FAIL>` | `<PASS/FAIL>` | Tránh loại oan mẫu hợp lệ |

---

## 3. Cấu hình sinh & Số liệu trung thực

> **Lưu ý:** Toàn bộ số liệu dưới đây được tính tự động từ `data/raw_rollouts.jsonl` bằng `src/stats.py` (lưu tại `data/stats_summary.json`). Không chỉnh sửa tay.

- **Model sử dụng:** `<tên model ID chính xác trên OpenRouter>` (chạy ngày `<YYYY-MM-DD>`)
- **Cấu hình:** `temperature = <0.75>`, `max_tokens = <1024>`, preset `<pilot / main / budget_safe_50rpd>`
- **Số liệu tổng hợp:**
  - Số task: `<N>` (`<N_select>` SELECT + `<N_mutation>` MUTATION)
  - Tổng số lượt gọi (rollouts): `<N * k>` (`<k>` lượt/task) — lỗi API: `<api_errors>`
  - Tổng lượt `PASS`: `<total_pass>` / `<valid_rollouts>` (`<pass_rate%>`)
  - Phân theo task: `<n_any_pass>` task có ≥ 1 PASS (dùng cho SFT) · `<n_mixed>` task có cả PASS & FAIL (dùng ghép cặp DPO) · `<n_all_fail>` task toàn FAIL · `<n_all_pass>` task toàn PASS
  - **Dataset đầu ra:**
    - `data/dataset_sft.jsonl`: `<sft_raw>` PASS gốc → **`<sft_deduped>` mẫu sau dedupe**
    - `data/dataset_dpo.jsonl`: **`<dpo_pairs>` cặp `(chosen, rejected)`**
    - `data/rejected_examples.jsonl`: **`<rejected_sample_count>` mẫu bị loại** kèm lý do đại diện
- **Phân bố lỗi (`fail_reason`):** `<liệt kê số đếm từng fail_reason từ stats_summary.json>`

### Kiểm tra chấm tay đối chứng
- Chấm tay ngẫu nhiên `<15>` mẫu từ `data/raw_rollouts.jsonl`: đồng thuận với `verifier_v2` ở `<X/15>` mẫu.
- Ca lệch (nếu có): `<mô tả cụ thể task_id và nguyên nhân lệch>`.

---

## 4. Hướng dẫn chạy lại (Reproducibility)

```powershell
# 1. Cài dependencies và cấu hình key
pip install -r requirements.txt
copy .env.example .env   # điền OPENROUTER_API_KEY

# 2. Kiểm tra 100% reference_sql & chạy bộ red-team (không tốn API)
python -m src.tasks
python -m src.redteam

# 3. Sinh dữ liệu (chọn --mode pilot / main / budget_safe_50rpd, hoặc --mock để chạy thử offline)
python -m src.generator --mode pilot
python -m src.generator --mode main

# 4. Thống kê & xuất SFT / DPO / rejected datasets (tính lại mọi số liệu trong báo cáo)
python -m src.stats
```

---

## 5. Giới hạn hiện tại, phần chưa chạy & ghi nhận công cụ

- **Giới hạn đã biết của dữ liệu/verifier:**
  - Kết quả phụ thuộc vào 9 template tham số hóa; chưa phủ các tính năng SQL nâng cao hơn như trigger, FTS, JSON1, hay multi-turn sửa lỗi sau khi nhận thông báo lỗi SQLite.
  - Verifier v2 kiểm tra đúng/sai theo kết quả cuối (outcome-based) trên 2 snapshot, nên không bắt được trường hợp câu truy vấn viết rườm rà nhưng vẫn cho đúng kết quả trên cả A và B.
  - Dữ liệu không kèm bước fine-tune thực tế trên mô hình đích (lab dừng ở khâu tạo và kiểm chứng dataset).
- **Phần chưa chạy / thu gọn (nếu có):** `<ghi trung thực nếu bị rate limit OpenRouter hoặc chỉ chạy được một phần preset, hoặc ghi "Đã chạy đầy đủ pipeline trong configs/experiment.json">`.
- **Công cụ hỗ trợ:** Nhóm có sử dụng AI coding assistant để hỗ trợ thiết kế cấu trúc dự án, viết khung tài liệu và rà soát code; toàn bộ logic environment, verifier, ca red-team và kiểm tra số liệu đều do nhóm tự đọc hiểu, chạy kiểm chứng và chịu trách nhiệm.
