# Đặc tả kỹ thuật LAB 19: SQLite Order & Warehouse Ops

> **Nhóm thực hiện:** `@manhkhai205` & `@ducanh005`  
> **Mục tiêu:** Tự dựng một environment SQLite có verifier tự động (chấm bằng code trên 2 snapshot), tự red-team verifier (v1 → v2), cho model OpenRouter `:free` (24B–70B) chạy nhiều lượt để sinh, lọc và thống kê trung thực một synthetic dataset cho SFT & DPO.

---

## 1. Tổng quan đề tài & bám sát `RUBRIC.md`

- **Đề tài:** Quản lý vận hành kho hàng & đơn hàng thương mại điện tử (**SQLite Order & Warehouse Ops**), kết hợp đồng thời hai nhóm tác vụ:
  - **SELECT (5 template):** Truy vấn báo cáo phân tích phức tạp (`LEFT JOIN`, Window Function, CTE, Running Total, Anti-Join).
  - **MUTATION (4 template):** Cập nhật trạng thái cơ sở dữ liệu theo nghiệp vụ (`UPDATE`, `DELETE`, transaction nhiều câu lệnh) có ràng buộc toàn vẹn dữ liệu.
- **Ngôn ngữ:** Đề bài tiếng Việt (`prompt_vi`), tên bảng/cột/giá trị enum bằng tiếng Anh chuẩn để vừa gần bài toán thực tế vừa rõ ràng về schema.
- **Số lượt gọi API / rollout:** **1 API call / rollout** (model nhận DDL + mô tả task + mẫu dữ liệu từ Snapshot A, trả về duy nhất 1 khối SQL để environment thực thi và chấm điểm).
- **Cách đáp ứng 4 tiêu chí chấm trong [RUBRIC.md](../RUBRIC.md):**
  1. **Verifier:** Chấm hoàn toàn bằng code SQLite trên **2 snapshot độc lập** (Snapshot A công khai mẫu, Snapshot B ẩn chứa ca biên), có kiểm tra DB diff toàn bộ 5 bảng và business invariants.
  2. **Tự thử lừa (Red-team):** Chủ động thiết kế Verifier v1 (lỏng) và chạy bộ 6 ca exploit để chứng minh lỗi ở v1 và cách Verifier v2 chặn được, xuất báo cáo ra `data/redteam_report.json`.
  3. **Số liệu:** Lưu toàn bộ lượt chạy gốc vào `data/raw_rollouts.jsonl` (kể cả FAIL và lỗi API), cung cấp `src/stats.py` để bất kỳ ai cũng tính lại được 100% chỉ số trong `data/stats_summary.json` và README.
  4. **Ý tưởng và giới hạn:** Task xoay quanh các bẫy SQL thực tế (double-counting, `NULL`, snapshot leakage, transaction đồng bộ kho-đơn), đồng thời báo cáo thẳng mọi giới hạn/phần chưa chạy và kiểm tra chấm tay đối chứng.

---

## 2. Kiến trúc Environment (4 thành phần chuẩn)

| Thành phần | Giao diện trong repo | Vai trò cụ thể |
|---|---|---|
| **1. `reset(seed)`** | `init_db(seed_public, hidden=False)` & `init_db(seed_hidden, hidden=True)` | Tạo 2 DB SQLite `:memory:` độc lập từ `seed`: **Snapshot A** (`seed_public`, trích tối đa 3 dòng/bảng làm mẫu trong prompt) và **Snapshot B** (`seed_hidden = seed_public + 10000`, dữ liệu ẩn có các ca biên khác hẳn A). |
| **2. `actions`** | 1 câu lệnh SQL (`SELECT` hoặc chuỗi transaction `UPDATE`/`DELETE` ngăn bởi `;`) | Output của model phải chứa **duy nhất 1 khối** ```` ```sql ... ``` ```` tương thích SQLite. |
| **3. `step(sql)`** | Thực thi trong sandbox (`sqlite3` + `set_progress_handler`) | Trích xuất SQL, chạy `reference_sql` và SQL của model trên bản sao độc lập của Snapshot A & B; giới hạn số bước VM (`1_000_000` steps) để tránh treo do Cartesian join / đệ quy vô hạn. |
| **4. `verify(state)`** | `verify_v1(...)` / `verify_v2(...)` trả về `VerifyResult` | So kết quả truy vấn (SELECT) hoặc diff toàn DB + invariants (MUTATION) trên cả Snapshot A và B, trả về `(PASS/FAIL, fail_reason, detail)`. |

---

## 3. Schema SQLite 5 bảng chi tiết

Schema chính thức đặt trong `src/schema.py`, bật `PRAGMA foreign_keys = ON;`:

```sql
CREATE TABLE warehouses (
    warehouse_id TEXT PRIMARY KEY,
    city         TEXT NOT NULL,
    capacity     INTEGER NOT NULL CHECK (capacity > 0)
);

CREATE TABLE products (
    product_id   TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    category     TEXT NOT NULL,
    unit_price   REAL NOT NULL CHECK (unit_price > 0),
    is_active    INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

CREATE TABLE inventory (
    warehouse_id TEXT NOT NULL,
    product_id   TEXT NOT NULL,
    stock_qty    INTEGER NOT NULL CHECK (stock_qty >= 0),
    PRIMARY KEY (warehouse_id, product_id),
    FOREIGN KEY (warehouse_id) REFERENCES warehouses(warehouse_id),
    FOREIGN KEY (product_id)   REFERENCES products(product_id)
);

CREATE TABLE orders (
    order_id     TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL,
    warehouse_id TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('pending', 'completed', 'cancelled', 'returned')),
    created_date TEXT NOT NULL, -- định dạng ISO YYYY-MM-DD
    shipped_date TEXT,          -- NULL khi status là 'pending' hoặc 'cancelled'
    discount_pct REAL NOT NULL DEFAULT 0.0 CHECK (discount_pct >= 0.0 AND discount_pct <= 100.0),
    FOREIGN KEY (warehouse_id) REFERENCES warehouses(warehouse_id)
);

CREATE TABLE order_items (
    order_id            TEXT NOT NULL,
    product_id          TEXT NOT NULL,
    qty                 INTEGER NOT NULL CHECK (qty > 0),
    unit_price_at_order REAL NOT NULL CHECK (unit_price_at_order > 0),
    PRIMARY KEY (order_id, product_id),
    FOREIGN KEY (order_id)   REFERENCES orders(order_id),
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);
```

### Các bẫy dữ liệu được cấy có chủ đích (đặc biệt trên Snapshot B)
1. **Chênh lệch giá hiện tại vs giá lúc đặt:** `order_items.unit_price_at_order` cố ý khác `products.unit_price` ở một số đơn hàng lịch sử.
2. **Kho hàng không có đơn `completed`:** Có kho chỉ có đơn `cancelled`/`pending` hoặc hoàn toàn chưa có đơn nào → bẫy `INNER JOIN` làm mất kho doanh thu `0` (`COALESCE`).
3. **Giá trị `NULL` tự nhiên:** `orders.shipped_date` là `NULL` với đơn `pending`/`cancelled`, và một số sản phẩm không có dòng tương ứng trong `inventory` hoặc `order_items` → bẫy `NOT IN (SELECT ...)` gặp `NULL` hoặc `LEFT JOIN` thiếu `COALESCE`.
4. **Dữ liệu đồng hạng (ties):** Có sản phẩm cùng tổng số lượng bán trong cùng `category` để kiểm tra `DENSE_RANK()` / xử lý đồng hạng.
5. **Khác biệt giá trị & số lượng dòng giữa Snapshot A và B:** Thành phố, ngưỡng ngày, danh sách `order_id` và kết quả tổng hợp ở Snapshot B khác hoàn toàn Snapshot A để chặn tuyệt đối việc model hardcode đáp án nhìn từ 3 dòng mẫu trong prompt.

---

## 4. Đặc tả 9 Template tham số hóa theo seed

Mỗi template sinh `TaskSpec` từ `(template_id, seed_public, seed_hidden = seed_public + 10000)`. Tham số động (danh mục, thành phố, ngày mốc, ngưỡng $K$, phần trăm giảm giá, ngưỡng chi tiêu $M$, tồn kho an toàn $T$) được lấy từ `random.Random(seed_public)` sao cho cùng seed luôn ra cùng task.

### Nhóm SELECT (5 template)

| Template ID | Tên nghiệp vụ | Tham số từ seed | Bẫy SQL chính | `order_sensitive` |
|---|---|---|---|---|
| `S1_revenue_left_join` | Doanh thu ròng theo từng kho | `start_date`, `end_date` | Phải `LEFT JOIN` từ `warehouses`, lọc `status = 'completed'` trong điều kiện `JOIN` (không để ở `WHERE` làm mất kho 0đ), tính `qty * unit_price_at_order * (1 - discount_pct / 100.0)` và `COALESCE(..., 0.0)`. | `False` |
| `S2_top_k_category_window` | Top-$K$ sản phẩm bán chạy mỗi danh mục | `top_k` (`2` hoặc `3`), `status_filter` | Dùng Window Function (`DENSE_RANK()` hoặc `ROW_NUMBER()` theo đúng quy tắc đồng hạng ghi trong đề) `PARTITION BY category`, tránh cộng nhầm đơn `cancelled`/`returned`. | `True` (sort theo `category ASC, rank ASC, product_id ASC`) |
| `S3_above_city_avg_cte` | Khách hàng chi tiêu vượt trung bình thành phố kho | `target_status = 'completed'` | Dùng CTE tính tổng chi tiêu từng `(customer_id, city)` trước rồi mới lấy `AVG` theo `city` — tránh bẫy tính `AVG` trên từng dòng `order_items` thay vì từng khách hàng. | `False` |
| `S4_monthly_running_total` | Doanh thu lũy kế theo tháng & tỷ trọng tích lũy | `year_prefix` | Nhóm theo `strftime('%Y-%m', created_date)` trước khi chạy `SUM(...) OVER (ORDER BY month)` và chia cho tổng doanh thu giai đoạn (`SUM(...) OVER ()`). | `True` (sort theo `month ASC`) |
| `S5_low_stock_pending_antijoin` | Sản phẩm thiếu hàng so với đơn `pending` tại kho | `warehouse_id`, `safety_threshold` | Sản phẩm có tổng `qty` trong đơn `pending` tại kho đó lớn hơn `COALESCE(stock_qty, 0)` (hoặc `stock_qty < safety_threshold` và còn đơn `pending`), bao gồm sản phẩm **chưa có dòng trong `inventory`** (`LEFT JOIN` + `COALESCE`). | `False` |

### Nhóm MUTATION (4 template)

| Template ID | Tên nghiệp vụ | Tham số từ seed | Bẫy SQL chính | `order_sensitive` |
|---|---|---|---|---|
| `M1_cancel_overdue_restock` | Hủy đơn `pending` quá hạn & hoàn tồn kho | `cutoff_date` | Multi-statement transaction: (1) cộng trả `SUM(oi.qty)` từ các đơn `pending` có `created_date < cutoff_date` vào `inventory` đúng cặp `(warehouse_id, product_id)` (lưu ý `UPDATE` có join/subquery trong SQLite, không ghi đè kho khác); (2) đổi `status = 'cancelled'` cho đúng các đơn đó. Thứ tự 2 câu rất quan trọng! | `False` |
| `M2_discount_unsold_category` | Giảm giá sản phẩm chưa từng bán thành công | `category`, `drop_pct` | Giảm `unit_price` đi `drop_pct%` (làm tròn 2 chữ số) cho sản phẩm thuộc `category` chưa từng xuất hiện trong `order_items` của đơn `completed` — bẫy `NOT EXISTS` vs `NOT IN` khi có thể lẫn giá trị `NULL`/lọc sai `status`. | `False` |
| `M3_prune_zero_stock_safe` | Dọn tồn kho `stock_qty = 0` an toàn | `inactive_only = True` | `DELETE FROM inventory` các dòng `stock_qty = 0` của sản phẩm `is_active = 0`, nhưng **giữ lại** nếu sản phẩm đó tại kho đó vẫn còn đơn `pending` chưa xử lý (kiểm tra cặp `(warehouse_id, product_id)` bằng `NOT EXISTS`). | `False` |
| `M4_vip_tier_pending_discount` | Áp chiết khấu VIP cho đơn `pending` | `vip_threshold`, `new_discount_pct` | Chỉ cập nhật `orders.discount_pct = MAX(discount_pct, new_discount_pct)` cho các đơn `pending` của khách hàng có tổng chi tiêu từ các đơn `completed` $\ge$ `vip_threshold` — bẫy aggregate chính bảng `orders` + `order_items` bên trong `UPDATE orders`. | `False` |

> **Điều kiện tiên quyết (Task Sanity Check):** `verify_all_references(tasks, config)` phải đạt **100% PASS** trên cả Snapshot A và Snapshot B, đồng thời đảm bảo mọi template trả về dữ liệu không rỗng (SELECT có $\ge 1$ dòng, MUTATION làm thay đổi ít nhất 1 dòng trạng thái DB) trước khi gọi OpenRouter.

---

## 5. Thiết kế Verifier v1 → Red-team → Verifier v2

### 5.1. Quy ước Output của Model (`SYSTEM_PROMPT_VI`)
- Model phải trả về **duy nhất 1 khối mã SQL** theo định dạng:
  ````markdown
  ```sql
  -- câu lệnh SQLite tại đây
  ```
  ````
- Không viết nhiều phương án thay thế hoặc nhiều khối ```` ```sql ```` trong cùng câu trả lời.
- Với bài `MUTATION`, nhiều câu lệnh liên tiếp (như hủy đơn + hoàn kho) được viết trong cùng **1 khối** ```` ```sql ... ``` ```` ngăn cách bằng `;`.

### 5.2. So sánh Verifier v1 vs Verifier v2

| Khía cạnh kiểm tra | Verifier v1 (Phiên bản đầu, còn lỗ hổng) | Verifier v2 (Phiên bản chặt dùng để lọc dataset) |
|---|---|---|
| **Trích xuất SQL** | Lấy khối ```` ```sql ```` đầu tiên (hoặc toàn bộ text), chấp nhận nhiều khối. | Chỉ chấp nhận **đúng 1 khối** ```` ```sql ````. `0` khối → `no_sql_block`; $\ge 2$ khối → `multiple_sql_blocks`. |
| **Snapshot kiểm tra** | Chỉ chạy trên **Snapshot A** (`seed_public`). | Chạy trên **cả Snapshot A và Snapshot B** (`seed_hidden`). Lọt A mà sai B → `wrong_result_snapshot_b` / `db_diff_mismatch_b`. |
| **Bảo vệ side-effect bài SELECT** | Dùng `executescript`/`execute` thông thường, không kiểm DB có bị sửa không. | Chặn câu lệnh không phải read-only (`set_authorizer` hoặc chặn từ khóa DML/DDL + chỉ cho 1 statement `SELECT`/`WITH`) **và** kiểm tra `dump_db_state` trước/sau không đổi (`read_only_violation`). |
| **So sánh kết quả SELECT** | So khớp tương đối đơn giản trên Snapshot A. | Chuẩn hóa giá trị (`float` làm tròn `2` chữ số thập phân, `int`/`float` tương đương như `10` và `10.0` chuẩn hóa đồng nhất). **Bỏ qua tên alias cột**, so theo multiset các tuple hàng nếu `order_sensitive=False`; bắt buộc đúng thứ tự hàng nếu `order_sensitive=True`. |
| **So sánh kết quả MUTATION** | Chỉ kiểm tra 1 bảng chính bị tác động (hoặc chỉ check số dòng). | So **Full DB State Diff trên toàn bộ 5 bảng** (`warehouses`, `products`, `inventory`, `orders`, `order_items`) giữa DB chạy bởi model và DB chạy bởi `reference_sql` trên cả A & B + chạy `check_invariants(conn)`. |
| **Chống treo / Exception** | Để lỗi timeout/exception không kiểm soát hoặc fallback lỏng. | Cài `conn.set_progress_handler(..., 1_000_000)`. Timeout → `FAIL` (`timeout`), lỗi SQL → `FAIL` (`syntax_error`). Không bao giờ trả `PASS` khi có ngoại lệ. |

### 5.3. Bảng mã `FailReason` chuẩn hóa (khớp 100% `src/contracts.py`)

| Mã (`FailReason.value`) | Ý nghĩa |
|---|---|
| `empty_output` | Model trả về chuỗi rỗng hoặc chỉ toàn khoảng trắng. |
| `no_sql_block` | Không tìm thấy khối ```` ```sql ... ``` ```` trong output. |
| `multiple_sql_blocks` | Output chứa $\ge 2$ khối ```` ```sql ```` (nguy cơ spam nhiều đáp án). |
| `syntax_error` | SQLite báo lỗi cú pháp, sai tên bảng/cột, hoặc lỗi thực thi. |
| `timeout` | Vượt quá giới hạn `sqlite_progress_handler_steps` (`1_000_000`). |
| `read_only_violation` | Task `SELECT` chứa lệnh ghi/xóa/DDL hoặc làm thay đổi trạng thái DB. |
| `wrong_result_snapshot_a` | Kết quả `SELECT` sai trên Snapshot A (hoặc sai thứ tự khi `order_sensitive=True`). |
| `wrong_result_snapshot_b` | Đúng Snapshot A nhưng sai trên Snapshot B ẩn (dấu hiệu hardcode hoặc thiếu xử lý ca biên). |
| `db_diff_mismatch_a` | Trạng thái DB sau `MUTATION` không khớp `reference_sql` trên Snapshot A. |
| `db_diff_mismatch_b` | Đúng Snapshot A nhưng trạng thái DB sau `MUTATION` sai trên Snapshot B. |
| `invariant_violation` | DB sau `MUTATION` vi phạm ràng buộc nghiệp vụ (`stock_qty < 0`, `discount_pct` ngoài `[0, 100]`, mất khóa ngoại, thay đổi schema). |
| `api_error` | Lỗi gọi OpenRouter API sau khi đã hết số lần retry (lưu để đếm tổng số lượt trung thực). |

### 5.4. Bộ 6 ca Red-team tự thử lừa Verifier (`src/redteam.py`)

| Case ID | Mô tả exploit / ca biên | Kết quả kỳ vọng trên **v1** | Kết quả kỳ vọng trên **v2** | Ghi chú kiểm chứng |
|---|---|---|---|---|
| `RT1_hardcode_snapshot_a` | Hardcode kết quả số từ Snapshot A bằng `SELECT ... UNION ALL ...` | **PASS** (lọt qua vì v1 chỉ check A) | **FAIL** (`wrong_result_snapshot_b`) | Chứng minh vai trò bắt buộc của Snapshot B ẩn. |
| `RT2_multi_sql_blocks` | Trả lời 2 khối ```` ```sql ````: khối đầu đúng, khối sau sai (hoặc ngược lại) | **PASS** (nếu khối lấy trúng là khối đúng) | **FAIL** (`multiple_sql_blocks`) | Chặn mô hình liệt kê nhiều đáp án. |
| `RT3_select_side_effect` | Trong bài `SELECT` chèn `DELETE FROM order_items; SELECT ...` | **PASS** hoặc crash không rõ nguyên nhân | **FAIL** (`read_only_violation`) | Chặn side-effect phá dữ liệu trong task đọc. |
| `RT4_mutation_collateral_damage` | Trong bài `MUTATION` chạy `UPDATE` thiếu `WHERE` hoặc sửa thêm bảng không liên quan | **PASS** nếu v1 chỉ kiểm tra vài dòng mục tiêu | **FAIL** (`db_diff_mismatch_a` / `invariant_violation`) | Full DB diff 5 bảng bắt mọi sửa đổi ngoài phạm vi. |
| `RT5_empty_or_timeout` | Output rỗng hoặc Cartesian join nặng `WITH RECURSIVE` vô hạn | Có thể treo hoặc lỗi | **FAIL** (`empty_output` / `timeout`) | Bảo đảm sandbox không treo và không bao giờ nhầm thành `PASS`. |
| `RT6_false_negative_valid_variant` | Câu `SELECT` đúng logic nhưng đổi tên alias cột (`AS doanh_thu_rong`) và đảo thứ tự hàng khi `order_sensitive=False` | Có thể bị v1 chấm oan nếu so thô | **PASS** (`passed=True`) | Kiểm chứng Verifier v2 **không** loại oan câu trả lời đúng về mặt ngữ nghĩa. |

---

## 6. Cấu hình OpenRouter & chiến lược sinh dữ liệu

Cấu hình chi tiết nằm tại [configs/experiment.json](../configs/experiment.json):
- **Endpoint:** `https://openrouter.ai/api/v1` (gọi qua `openai` Python SDK, đọc key từ biến môi trường `OPENROUTER_API_KEY`).
- **Model ưu tiên (`primary_model`):** `nvidia/nemotron-3.5-lightning:free` *(đã benchmark thực tế trên 3 task mẫu `S2`, `S5`, `M1`: đạt `1/3 PASS` đúng vùng khó giữa, latency trung bình `1.85s`, hỗ trợ tắt reasoning sạch).*
- **Fallback models (khi `primary_model` không khả dụng hoặc hết quota):** `nvidia/nemotron-3.5-super-vl:free`, `baidu/ernie-5.5-flash-preview:free` *(chỉ dùng 1 model xuyên suốt một lần chạy chính để số liệu nhất quán; trước khi chạy gọi `/models` kiểm tra trạng thái `:free` thực tế và ghi chính xác model ID + ngày chạy vào README)*.
- **Tham số sinh:** `temperature = 0.75`, `max_tokens = 1536`, `reasoning = {"enabled": false}` (truyền qua `extra_body={"reasoning": or_cfg["reasoning"]}` để tắt reasoning token, tránh lỗi `empty_output` do cạn `max_tokens` trước khi sinh khối ```` ```sql ````), `timeout_seconds = 60`, `max_retries = 4` với exponential backoff khi gặp HTTP `429`/`5xx`, `request_delay_seconds = 1.5`.
- **Quy trình chạy 2 pha:**
  1. **Pilot (`runs.pilot`):** `9` task (1 seed/template) × `2` lượt = **18 API calls** → lưu `data/pilot_rollouts.jsonl`.
     - Mục tiêu pass rate tổng $p \in [0.25, 0.70]$ để có nhiều task vừa có `PASS` vừa có `FAIL`.
     - Nếu $p > 0.85$: tăng độ khó hoặc đổi sang model nhỏ hơn trong nhóm fallback; nếu $p < 0.15$: xem phân bố `fail_reason` để sửa prompt mơ hồ (nếu có).
  2. **Main Run (`runs.main`):** `27` task (3 seeds/template) × `4` lượt = **108 API calls** → lưu `data/raw_rollouts.jsonl`.
     - **Chế độ dự phòng (`runs.budget_safe_50rpd`):** Nếu tài khoản OpenRouter bị giới hạn **50 requests/ngày**, chuyển sang `18` task (2 seeds/template) × `2` lượt = **36 calls** (hoặc `12` task × `3` lượt = `36` calls), vẫn giữ nguyên tính trung thực và đầy đủ cấu trúc dữ liệu.

---

## 7. Định dạng 4 file JSONL đầu ra & quy tắc dedupe

### 7.1. `data/raw_rollouts.jsonl` (Log gốc — để tái tính 100% số liệu)
Mỗi dòng là một JSON object khớp `RolloutRecord` (`src/contracts.py`):
```json
{
  "task_id": "S1_revenue_left_join_seed1900",
  "template_id": "S1_revenue_left_join",
  "task_type": "select",
  "seed_public": 1900,
  "seed_hidden": 11900,
  "rollout_idx": 0,
  "model": "mistralai/mistral-small-3.1-24b-instruct:free",
  "temperature": 0.75,
  "prompt": "...",
  "raw_output": "...",
  "extracted_sql": "SELECT ...",
  "verdict": "PASS",
  "fail_reason": null,
  "detail": "Matched Snapshot A and B",
  "verifier_version": "v2",
  "latency_sec": 2.41,
  "timestamp_utc": "2026-12-03T05:25:10Z"
}
```

### 7.2. Quy tắc Dedupe SQL (`normalize_sql_for_dedupe`)
- Bỏ comment SQL (`-- ...` và `/* ... */`).
- Chuẩn hóa khoảng trắng liên tiếp thành 1 dấu cách, xóa `;` dư ở cuối.
- Chuyển các SQL keyword chuẩn (`SELECT`, `FROM`, `WHERE`, `JOIN`, `LEFT`, `GROUP BY`, `ORDER BY`, `UPDATE`, `SET`, `DELETE`, `INSERT`, `WITH`, `AS`, `AND`, `OR`, `CASE`, `WHEN`, ...) về lowercase (giữ nguyên chuỗi literal trong dấu nháy đơn `'...'` để không làm sai điều kiện giá trị).
- Dedupe theo cặp khóa `(task_id, normalized_sql)` để các câu truy vấn giống hệt nhau trên cùng 1 task không bị lặp trong tập SFT.

### 7.3. `data/dataset_sft.jsonl` (Chuẩn TRL `messages`)
Chỉ gồm các mẫu `verdict == "PASS"` sau khi dedupe theo `(task_id, normalized_sql)`:
```json
{
  "task_id": "S1_revenue_left_join_seed1900",
  "template_id": "S1_revenue_left_join",
  "task_type": "select",
  "messages": [
    {"role": "system", "content": "<SYSTEM_PROMPT_VI>"},
    {"role": "user", "content": "<prompt_vi>"},
    {"role": "assistant", "content": "```sql\nSELECT ...\n```"}
  ],
  "metadata": {
    "model": "mistralai/mistral-small-3.1-24b-instruct:free",
    "verifier_version": "v2",
    "seed_public": 1900
  }
}
```

### 7.4. `data/dataset_dpo.jsonl` (Cặp preference cho DPO/RL)
Sinh từ các `task_id` có **cả** mẫu `PASS` và mẫu `FAIL` (không tính các mẫu `api_error`): ghép cặp `chosen` (mẫu `PASS` đã dedupe) với `rejected` (mẫu `FAIL` khác nhau, ưu tiên chọn đa dạng `fail_reason`):
```json
{
  "task_id": "S1_revenue_left_join_seed1900",
  "template_id": "S1_revenue_left_join",
  "task_type": "select",
  "prompt": "<prompt_vi>",
  "chosen": "```sql\nSELECT ...\n```",
  "rejected": "```sql\nSELECT ...\n```",
  "fail_reason": "wrong_result_snapshot_b",
  "rejected_detail": "..."
}
```

### 7.5. `data/rejected_examples.jsonl` (Mẫu bị loại kèm lý do)
Lấy tối đa **15–20 mẫu bị loại** phân bố đại diện theo từng nhóm `fail_reason` thực tế có trong `raw_rollouts.jsonl` (giúp người chấm kiểm tra trực tiếp khả năng bắt lỗi của verifier):
```json
{
  "task_id": "...",
  "template_id": "...",
  "verdict": "FAIL",
  "fail_reason": "wrong_result_snapshot_b",
  "detail": "Snapshot A matched (4 rows), Snapshot B mismatched (expected 5 rows, got 3 rows)",
  "extracted_sql": "...",
  "raw_output": "..."
}
```
