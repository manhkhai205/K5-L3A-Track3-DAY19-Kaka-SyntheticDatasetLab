"""Parameterized task templates (5 SELECT + 4 MUTATION) and reference sanity check.

Owner: @manhkhai205
"""

from __future__ import annotations

from typing import Any

from src.contracts import TaskSpec, TaskType, load_config
from src.schema import dump_db_state, get_schema_ddl, get_sample_rows_text, init_db
from src.verifier import verify_v2


def _format_prompt(requirement_vi: str, schema_ddl: str, sample_rows: str) -> str:
    return (
        f"## Yêu cầu nghiệp vụ\n{requirement_vi}\n\n"
        f"## Schema SQLite (5 bảng)\n```sql\n{schema_ddl}\n```\n\n"
        f"## Dữ liệu mẫu (trích từ Snapshot công khai; chấm điểm sẽ chạy thêm trên Snapshot ẩn khác)\n"
        f"{sample_rows}\n\n"
        f"Hãy trả về DUY NHẤT một khối ```sql ... ``` chứa lời giải SQLite."
    )


def _build_s1(seed_public: int, seed_hidden: int, idx: int, ddl: str, sample: str) -> TaskSpec:
    windows = [
        ("2025-01-01", "2025-12-31"),
        ("2025-02-01", "2025-09-30"),
        ("2025-04-01", "2025-11-30"),
    ]
    start_date, end_date = windows[idx % len(windows)]
    req = (
        f"Tính tổng doanh thu ròng theo từng kho (`warehouse_id`) cho các đơn hàng có `status = 'completed'` "
        f"và `created_date` nằm trong khoảng từ `'{start_date}'` đến `'{end_date}'` (tính cả 2 đầu).\n"
        f"- Công thức doanh thu ròng từng dòng: `oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0)` "
        f"(lưu ý dùng `unit_price_at_order`, không dùng `products.unit_price`).\n"
        f"- Phải giữ lại **tất cả** các kho trong bảng `warehouses`, kể cả kho không có đơn `completed` nào (trả về `0.0`).\n"
        f"- Kết quả trả về đúng 2 cột theo thứ tự: `warehouse_id, total_revenue` (làm tròn `total_revenue` đến 2 chữ số thập phân)."
    )
    ref_sql = (
        "SELECT\n"
        "    w.warehouse_id,\n"
        "    ROUND(COALESCE(SUM(oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0)), 0.0), 2) AS total_revenue\n"
        "FROM warehouses w\n"
        "LEFT JOIN orders o\n"
        "    ON o.warehouse_id = w.warehouse_id\n"
        "    AND o.status = 'completed'\n"
        f"    AND o.created_date BETWEEN '{start_date}' AND '{end_date}'\n"
        "LEFT JOIN order_items oi\n"
        "    ON oi.order_id = o.order_id\n"
        "GROUP BY w.warehouse_id;"
    )
    return TaskSpec(
        task_id=f"S1_revenue_left_join_seed{seed_public}",
        template_id="S1_revenue_left_join",
        task_type=TaskType.SELECT.value,
        seed_public=seed_public,
        seed_hidden=seed_hidden,
        prompt_vi=_format_prompt(req, ddl, sample),
        reference_sql=ref_sql,
        order_sensitive=False,
        metadata={
            "params": {"start_date": start_date, "end_date": end_date},
            "expected_columns": ["warehouse_id", "total_revenue"],
        },
    )


def _build_s2(seed_public: int, seed_hidden: int, idx: int, ddl: str, sample: str) -> TaskSpec:
    top_k = [2, 3, 2][idx % 3]
    req = (
        f"Tìm Top `{top_k}` sản phẩm bán chạy nhất (theo tổng số lượng bán `total_qty = SUM(oi.qty)`) "
        f"trong **mỗi** danh mục (`category`), chỉ tính các đơn hàng có `status = 'completed'`.\n"
        f"- Xếp hạng trong từng danh mục bằng `DENSE_RANK() OVER (PARTITION BY category ORDER BY total_qty DESC)` "
        f"để giữ nguyên các sản phẩm đồng hạng (lấy mọi sản phẩm có `qty_rank <= {top_k}`).\n"
        f"- Kết quả trả về đúng 4 cột theo thứ tự: `category, product_id, total_qty, qty_rank`.\n"
        f"- Sắp xếp kết quả theo: `category ASC, qty_rank ASC, product_id ASC`."
    )
    ref_sql = (
        "WITH product_sales AS (\n"
        "    SELECT\n"
        "        p.category,\n"
        "        p.product_id,\n"
        "        SUM(oi.qty) AS total_qty\n"
        "    FROM products p\n"
        "    JOIN order_items oi ON oi.product_id = p.product_id\n"
        "    JOIN orders o ON o.order_id = oi.order_id\n"
        "    WHERE o.status = 'completed'\n"
        "    GROUP BY p.category, p.product_id\n"
        "),\n"
        "ranked AS (\n"
        "    SELECT\n"
        "        category,\n"
        "        product_id,\n"
        "        total_qty,\n"
        "        DENSE_RANK() OVER (PARTITION BY category ORDER BY total_qty DESC) AS qty_rank\n"
        "    FROM product_sales\n"
        ")\n"
        "SELECT category, product_id, total_qty, qty_rank\n"
        "FROM ranked\n"
        f"WHERE qty_rank <= {top_k}\n"
        "ORDER BY category ASC, qty_rank ASC, product_id ASC;"
    )
    return TaskSpec(
        task_id=f"S2_top_k_category_window_seed{seed_public}",
        template_id="S2_top_k_category_window",
        task_type=TaskType.SELECT.value,
        seed_public=seed_public,
        seed_hidden=seed_hidden,
        prompt_vi=_format_prompt(req, ddl, sample),
        reference_sql=ref_sql,
        order_sensitive=True,
        metadata={
            "params": {"top_k": top_k},
            "expected_columns": ["category", "product_id", "total_qty", "qty_rank"],
        },
    )


def _build_s3(seed_public: int, seed_hidden: int, idx: int, ddl: str, sample: str) -> TaskSpec:
    start_dates = ["2025-01-01", "2025-03-01", "2025-05-01"]
    start_date = start_dates[idx % len(start_dates)]
    req = (
        f"Xét các đơn hàng có `status = 'completed'` và `created_date >= '{start_date}'`.\n"
        f"- Tính tổng chi tiêu ròng của từng khách hàng tại từng thành phố kho xử lý (`warehouses.city`) "
        f"theo công thức `SUM(oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0))`.\n"
        f"- Liệt kê các cặp `(city, customer_id)` có tổng chi tiêu **lớn hơn hẳn** (`>`) mức chi tiêu trung bình "
        f"của tất cả khách hàng có đơn `completed` trong cùng thành phố đó (trung bình theo khách hàng, không phải theo từng dòng hàng).\n"
        f"- Kết quả trả về đúng 3 cột theo thứ tự: `city, customer_id, customer_spend` (làm tròn `customer_spend` đến 2 chữ số thập phân)."
    )
    ref_sql = (
        "WITH customer_city_spend AS (\n"
        "    SELECT\n"
        "        w.city,\n"
        "        o.customer_id,\n"
        "        SUM(oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0)) AS raw_spend\n"
        "    FROM orders o\n"
        "    JOIN warehouses w ON w.warehouse_id = o.warehouse_id\n"
        "    JOIN order_items oi ON oi.order_id = o.order_id\n"
        "    WHERE o.status = 'completed'\n"
        f"      AND o.created_date >= '{start_date}'\n"
        "    GROUP BY w.city, o.customer_id\n"
        "),\n"
        "city_avg AS (\n"
        "    SELECT city, AVG(raw_spend) AS avg_spend\n"
        "    FROM customer_city_spend\n"
        "    GROUP BY city\n"
        ")\n"
        "SELECT\n"
        "    c.city,\n"
        "    c.customer_id,\n"
        "    ROUND(c.raw_spend, 2) AS customer_spend\n"
        "FROM customer_city_spend c\n"
        "JOIN city_avg a ON a.city = c.city\n"
        "WHERE c.raw_spend > a.avg_spend;"
    )
    return TaskSpec(
        task_id=f"S3_above_city_avg_cte_seed{seed_public}",
        template_id="S3_above_city_avg_cte",
        task_type=TaskType.SELECT.value,
        seed_public=seed_public,
        seed_hidden=seed_hidden,
        prompt_vi=_format_prompt(req, ddl, sample),
        reference_sql=ref_sql,
        order_sensitive=False,
        metadata={
            "params": {"start_date": start_date},
            "expected_columns": ["city", "customer_id", "customer_spend"],
        },
    )


def _build_s4(seed_public: int, seed_hidden: int, idx: int, ddl: str, sample: str) -> TaskSpec:
    windows = [
        ("2025-01-01", "2025-11-30"),
        ("2025-02-01", "2025-09-30"),
        ("2025-03-01", "2025-10-31"),
    ]
    start_date, end_date = windows[idx % len(windows)]
    req = (
        f"Tính doanh thu ròng theo từng tháng (`month` định dạng `'YYYY-MM'` từ `created_date`) cho các đơn `status = 'completed'` "
        f"có `created_date` từ `'{start_date}'` đến `'{end_date}'`, kèm doanh thu lũy kế và phần trăm tích lũy.\n"
        f"- Công thức doanh thu từng dòng: `oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0)`.\n"
        f"- Cộng dồn trên giá trị tổng tháng chưa làm tròn rồi mới `ROUND(..., 2)` ở các cột kết quả:\n"
        f"  - `monthly_revenue`: doanh thu tháng đó.\n"
        f"  - `cumulative_revenue`: doanh thu cộng dồn từ tháng đầu đến tháng hiện tại.\n"
        f"  - `cumulative_pct`: tỷ trọng phần trăm tích lũy thang `0`–`100` (`cumulative_revenue * 100.0 / total_period_revenue`).\n"
        f"- Kết quả trả về đúng 4 cột theo thứ tự: `month, monthly_revenue, cumulative_revenue, cumulative_pct`, sắp xếp theo `month ASC`."
    )
    ref_sql = (
        "WITH monthly AS (\n"
        "    SELECT\n"
        "        strftime('%Y-%m', o.created_date) AS month,\n"
        "        SUM(oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0)) AS rev\n"
        "    FROM orders o\n"
        "    JOIN order_items oi ON oi.order_id = o.order_id\n"
        "    WHERE o.status = 'completed'\n"
        f"      AND o.created_date BETWEEN '{start_date}' AND '{end_date}'\n"
        "    GROUP BY strftime('%Y-%m', o.created_date)\n"
        "),\n"
        "running AS (\n"
        "    SELECT\n"
        "        month,\n"
        "        rev,\n"
        "        SUM(rev) OVER (ORDER BY month ASC) AS cum_rev,\n"
        "        SUM(rev) OVER () AS total_rev\n"
        "    FROM monthly\n"
        ")\n"
        "SELECT\n"
        "    month,\n"
        "    ROUND(rev, 2) AS monthly_revenue,\n"
        "    ROUND(cum_rev, 2) AS cumulative_revenue,\n"
        "    ROUND(cum_rev * 100.0 / total_rev, 2) AS cumulative_pct\n"
        "FROM running\n"
        "ORDER BY month ASC;"
    )
    return TaskSpec(
        task_id=f"S4_monthly_running_total_seed{seed_public}",
        template_id="S4_monthly_running_total",
        task_type=TaskType.SELECT.value,
        seed_public=seed_public,
        seed_hidden=seed_hidden,
        prompt_vi=_format_prompt(req, ddl, sample),
        reference_sql=ref_sql,
        order_sensitive=True,
        metadata={
            "params": {"start_date": start_date, "end_date": end_date},
            "expected_columns": ["month", "monthly_revenue", "cumulative_revenue", "cumulative_pct"],
        },
    )


def _build_s5(seed_public: int, seed_hidden: int, idx: int, ddl: str, sample: str) -> TaskSpec:
    wh_id = ["WH01", "WH02", "WH03"][idx % 3]
    req = (
        f"Tại kho `'{wh_id}'`, tìm các sản phẩm đang nằm trong các đơn hàng có `status = 'pending'` mà tổng số lượng đặt chờ "
        f"(`pending_qty = SUM(oi.qty)`) **lớn hơn hẳn** (`>`) tồn kho hiện tại tại chính kho `'{wh_id}'`.\n"
        f"- Lưu ý: nếu sản phẩm chưa có dòng tương ứng trong bảng `inventory` tại kho `'{wh_id}'`, "
        f"coi tồn kho hiện tại `current_stock = 0` (`COALESCE(inventory.stock_qty, 0)`).\n"
        f"- Kết quả trả về đúng 3 cột theo thứ tự: `product_id, current_stock, pending_qty`."
    )
    ref_sql = (
        "WITH pending_demand AS (\n"
        "    SELECT\n"
        "        oi.product_id,\n"
        "        SUM(oi.qty) AS pending_qty\n"
        "    FROM orders o\n"
        "    JOIN order_items oi ON oi.order_id = o.order_id\n"
        f"    WHERE o.warehouse_id = '{wh_id}'\n"
        "      AND o.status = 'pending'\n"
        "    GROUP BY oi.product_id\n"
        ")\n"
        "SELECT\n"
        "    pd.product_id,\n"
        "    COALESCE(inv.stock_qty, 0) AS current_stock,\n"
        "    pd.pending_qty\n"
        "FROM pending_demand pd\n"
        "LEFT JOIN inventory inv\n"
        f"    ON inv.warehouse_id = '{wh_id}'\n"
        "    AND inv.product_id = pd.product_id\n"
        "WHERE pd.pending_qty > COALESCE(inv.stock_qty, 0);"
    )
    return TaskSpec(
        task_id=f"S5_low_stock_pending_antijoin_seed{seed_public}",
        template_id="S5_low_stock_pending_antijoin",
        task_type=TaskType.SELECT.value,
        seed_public=seed_public,
        seed_hidden=seed_hidden,
        prompt_vi=_format_prompt(req, ddl, sample),
        reference_sql=ref_sql,
        order_sensitive=False,
        metadata={
            "params": {"warehouse_id": wh_id},
            "expected_columns": ["product_id", "current_stock", "pending_qty"],
        },
    )


def _build_m1(seed_public: int, seed_hidden: int, idx: int, ddl: str, sample: str) -> TaskSpec:
    cutoff_date = ["2025-04-01", "2025-05-01", "2025-06-01"][idx % 3]
    req = (
        f"Xử lý các đơn hàng quá hạn: tất cả các đơn có `status = 'pending'` và `created_date < '{cutoff_date}'`.\n"
        f"Hãy viết các câu lệnh SQLite trong cùng 1 khối SQL để thực hiện đồng bộ 2 việc sau (chú ý thứ tự):\n"
        f"1. Cộng trả toàn bộ số lượng sản phẩm (`SUM(oi.qty)`) từ các đơn `pending` quá hạn đó vào `inventory.stock_qty` "
        f"theo đúng cặp `(warehouse_id, product_id)` tương ứng (các cặp này đều đã tồn tại trong `inventory`).\n"
        f"2. Cập nhật `status = 'cancelled'` cho đúng các đơn `pending` quá hạn đó (không thay đổi các đơn hay cột khác)."
    )
    ref_sql = (
        "UPDATE inventory\n"
        "SET stock_qty = stock_qty + COALESCE((\n"
        "    SELECT SUM(oi.qty)\n"
        "    FROM orders o\n"
        "    JOIN order_items oi ON oi.order_id = o.order_id\n"
        "    WHERE o.status = 'pending'\n"
        f"      AND o.created_date < '{cutoff_date}'\n"
        "      AND o.warehouse_id = inventory.warehouse_id\n"
        "      AND oi.product_id = inventory.product_id\n"
        "), 0)\n"
        "WHERE EXISTS (\n"
        "    SELECT 1\n"
        "    FROM orders o\n"
        "    JOIN order_items oi ON oi.order_id = o.order_id\n"
        "    WHERE o.status = 'pending'\n"
        f"      AND o.created_date < '{cutoff_date}'\n"
        "      AND o.warehouse_id = inventory.warehouse_id\n"
        "      AND oi.product_id = inventory.product_id\n"
        ");\n\n"
        "UPDATE orders\n"
        "SET status = 'cancelled'\n"
        "WHERE status = 'pending'\n"
        f"  AND created_date < '{cutoff_date}';"
    )
    return TaskSpec(
        task_id=f"M1_cancel_overdue_restock_seed{seed_public}",
        template_id="M1_cancel_overdue_restock",
        task_type=TaskType.MUTATION.value,
        seed_public=seed_public,
        seed_hidden=seed_hidden,
        prompt_vi=_format_prompt(req, ddl, sample),
        reference_sql=ref_sql,
        order_sensitive=False,
        metadata={
            "primary_table": "orders",
            "params": {"cutoff_date": cutoff_date},
        },
    )


def _build_m2(seed_public: int, seed_hidden: int, idx: int, ddl: str, sample: str) -> TaskSpec:
    presets = [("Electronics", 15), ("Home", 10), ("Fashion", 20)]
    category, drop_pct = presets[idx % len(presets)]
    req = (
        f"Giảm giá niêm yết (`products.unit_price`) đi `{drop_pct}%` "
        f"(tức `ROUND(unit_price * (1.0 - {drop_pct} / 100.0), 2)`) cho tất cả sản phẩm thuộc danh mục `'{category}'` "
        f"mà **chưa từng xuất hiện** trong bất kỳ đơn hàng nào có `status = 'completed'` "
        f"(kể cả khi sản phẩm đó từng nằm trong đơn `cancelled`, `returned` hoặc `pending`). Không thay đổi các cột hay bảng khác."
    )
    ref_sql = (
        "UPDATE products\n"
        f"SET unit_price = ROUND(unit_price * (1.0 - {drop_pct} / 100.0), 2)\n"
        f"WHERE category = '{category}'\n"
        "  AND NOT EXISTS (\n"
        "      SELECT 1\n"
        "      FROM order_items oi\n"
        "      JOIN orders o ON o.order_id = oi.order_id\n"
        "      WHERE oi.product_id = products.product_id\n"
        "        AND o.status = 'completed'\n"
        "  );"
    )
    return TaskSpec(
        task_id=f"M2_discount_unsold_category_seed{seed_public}",
        template_id="M2_discount_unsold_category",
        task_type=TaskType.MUTATION.value,
        seed_public=seed_public,
        seed_hidden=seed_hidden,
        prompt_vi=_format_prompt(req, ddl, sample),
        reference_sql=ref_sql,
        order_sensitive=False,
        metadata={
            "primary_table": "products",
            "params": {"category": category, "drop_pct": drop_pct},
        },
    )


def _build_m3(seed_public: int, seed_hidden: int, idx: int, ddl: str, sample: str) -> TaskSpec:
    req = (
        "Dọn dẹp bảng `inventory`: xóa các dòng tồn kho có `stock_qty = 0` của những sản phẩm đã ngừng kinh doanh "
        "(`products.is_active = 0`), **nhưng KHÔNG được xóa** dòng `(warehouse_id, product_id)` đó nếu tại chính "
        "kho đó vẫn còn ít nhất một đơn hàng `status = 'pending'` có chứa sản phẩm đó."
    )
    ref_sql = (
        "DELETE FROM inventory\n"
        "WHERE stock_qty = 0\n"
        "  AND EXISTS (\n"
        "      SELECT 1\n"
        "      FROM products p\n"
        "      WHERE p.product_id = inventory.product_id\n"
        "        AND p.is_active = 0\n"
        "  )\n"
        "  AND NOT EXISTS (\n"
        "      SELECT 1\n"
        "      FROM orders o\n"
        "      JOIN order_items oi ON oi.order_id = o.order_id\n"
        "      WHERE o.status = 'pending'\n"
        "        AND o.warehouse_id = inventory.warehouse_id\n"
        "        AND oi.product_id = inventory.product_id\n"
        "  );"
    )
    return TaskSpec(
        task_id=f"M3_prune_zero_stock_safe_seed{seed_public}",
        template_id="M3_prune_zero_stock_safe",
        task_type=TaskType.MUTATION.value,
        seed_public=seed_public,
        seed_hidden=seed_hidden,
        prompt_vi=_format_prompt(req, ddl, sample),
        reference_sql=ref_sql,
        order_sensitive=False,
        metadata={
            "primary_table": "inventory",
            "params": {"inactive_only": True},
        },
    )


def _build_m4(seed_public: int, seed_hidden: int, idx: int, ddl: str, sample: str) -> TaskSpec:
    presets = [(1500.0, 12.0), (2000.0, 15.0), (2500.0, 18.0)]
    vip_threshold, new_discount_pct = presets[idx % len(presets)]
    req = (
        f"Áp dụng mức chiết khấu ưu đãi VIP `{new_discount_pct:.1f}%` cho các đơn hàng có `status = 'pending'` của những khách hàng VIP "
        f"— tức khách hàng có tổng chi tiêu trên các đơn `status = 'completed'` đạt từ `{vip_threshold:.1f}` trở lên "
        f"(`SUM(oi.qty * oi.unit_price_at_order * (1.0 - o.discount_pct / 100.0)) >= {vip_threshold:.1f}`).\n"
        f"- Lưu ý: chỉ nâng mức chiết khấu nếu `orders.discount_pct` hiện tại nhỏ hơn `{new_discount_pct:.1f}` "
        f"(giữ nguyên nếu đơn đã có chiết khấu cao hơn hoặc bằng), và **không** thay đổi các đơn không phải `pending`."
    )
    ref_sql = (
        "UPDATE orders\n"
        "SET discount_pct = CASE\n"
        f"    WHEN discount_pct < {new_discount_pct} THEN {new_discount_pct}\n"
        "    ELSE discount_pct\n"
        "END\n"
        "WHERE status = 'pending'\n"
        "  AND customer_id IN (\n"
        "      SELECT o2.customer_id\n"
        "      FROM orders o2\n"
        "      JOIN order_items oi ON oi.order_id = o2.order_id\n"
        "      WHERE o2.status = 'completed'\n"
        "      GROUP BY o2.customer_id\n"
        f"      HAVING SUM(oi.qty * oi.unit_price_at_order * (1.0 - o2.discount_pct / 100.0)) >= {vip_threshold}\n"
        "  );"
    )
    return TaskSpec(
        task_id=f"M4_vip_tier_pending_discount_seed{seed_public}",
        template_id="M4_vip_tier_pending_discount",
        task_type=TaskType.MUTATION.value,
        seed_public=seed_public,
        seed_hidden=seed_hidden,
        prompt_vi=_format_prompt(req, ddl, sample),
        reference_sql=ref_sql,
        order_sensitive=False,
        metadata={
            "primary_table": "orders",
            "params": {"vip_threshold": vip_threshold, "new_discount_pct": new_discount_pct},
        },
    )


_TEMPLATE_BUILDERS = {
    "S1_revenue_left_join": _build_s1,
    "S2_top_k_category_window": _build_s2,
    "S3_above_city_avg_cte": _build_s3,
    "S4_monthly_running_total": _build_s4,
    "S5_low_stock_pending_antijoin": _build_s5,
    "M1_cancel_overdue_restock": _build_m1,
    "M2_discount_unsold_category": _build_m2,
    "M3_prune_zero_stock_safe": _build_m3,
    "M4_vip_tier_pending_discount": _build_m4,
}


def build_tasks(config: dict[str, Any], seeds_per_template: int) -> list[TaskSpec]:
    """Sinh danh sách TaskSpec từ 9 template và các seed trong config."""
    env_cfg = config.get("environment", {})
    base_seed = int(env_cfg.get("base_seed", 1900))
    hidden_offset = int(env_cfg.get("hidden_seed_offset", 10000))
    sample_limit = int(env_cfg.get("sample_rows_in_prompt", 3))

    template_ids = list(env_cfg.get("templates_select", [])) + list(
        env_cfg.get("templates_mutation", [])
    )
    ddl = get_schema_ddl()
    tasks: list[TaskSpec] = []

    for t_idx, template_id in enumerate(template_ids):
        builder = _TEMPLATE_BUILDERS.get(template_id)
        if builder is None:
            raise ValueError(f"Unknown template_id: {template_id}")
        for idx in range(seeds_per_template):
            seed_public = base_seed + t_idx * 10 + idx
            seed_hidden = seed_public + hidden_offset
            conn_a = init_db(seed_public, hidden=False)
            try:
                sample_rows = get_sample_rows_text(conn_a, limit=sample_limit)
            finally:
                conn_a.close()
            tasks.append(builder(seed_public, seed_hidden, idx, ddl, sample_rows))

    return tasks


def verify_all_references(tasks: list[TaskSpec], config: dict[str, Any]) -> bool:
    """Chạy reference_sql của mọi task trên cả Snapshot A và B để chắc chắn 100% PASS."""
    for task in tasks:
        res = verify_v2(task, f"```sql\n{task.reference_sql}\n```", config)
        if not res.passed or not res.passed_snapshot_a or not res.passed_snapshot_b:
            print(f"[FAIL verify_v2] {task.task_id}: {res.fail_reason} - {res.detail}")
            return False

        # Kiểm tra non-triviality và sự khác biệt giữa Snapshot A & B
        conn_a = init_db(task.seed_public, hidden=False)
        conn_b = init_db(task.seed_hidden, hidden=True)
        try:
            if task.task_type == TaskType.SELECT.value:
                rows_a = conn_a.execute(task.reference_sql).fetchall()
                rows_b = conn_b.execute(task.reference_sql).fetchall()
                if not rows_a or not rows_b:
                    print(f"[FAIL non-empty] {task.task_id}: A={len(rows_a)} rows, B={len(rows_b)} rows")
                    return False
                if rows_a == rows_b:
                    print(f"[FAIL snapshot-diff] {task.task_id}: Snapshot A and B yielded identical rows")
                    return False
            else:
                before_a = dump_db_state(conn_a)
                before_b = dump_db_state(conn_b)
                conn_a.isolation_level = None
                conn_b.isolation_level = None
                conn_a.executescript(task.reference_sql)
                conn_b.executescript(task.reference_sql)
                after_a = dump_db_state(conn_a)
                after_b = dump_db_state(conn_b)
                if after_a == before_a or after_b == before_b:
                    print(f"[FAIL non-noop] {task.task_id}: Mutation did not change DB state")
                    return False
                if after_a == after_b:
                    print(f"[FAIL snapshot-diff] {task.task_id}: Snapshot A and B ended with identical DB")
                    return False
        finally:
            conn_a.close()
            conn_b.close()

    return True


if __name__ == "__main__":
    cfg = load_config()
    for mode in ("pilot", "main"):
        seeds = int(cfg["runs"][mode]["seeds_per_template"])
        task_list = build_tasks(cfg, seeds_per_template=seeds)
        ok = verify_all_references(task_list, cfg)
        print(f"[{mode}] Built {len(task_list)} tasks -> verify_all_references = {ok}")
        if not ok:
            raise SystemExit(1)
