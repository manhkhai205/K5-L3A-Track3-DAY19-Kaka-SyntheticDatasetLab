"""SQLite schema DDL, seeded snapshot generator, and invariant checks.

Owner: @manhkhai205
"""

from __future__ import annotations

import datetime
import random
import sqlite3
from typing import Any

TABLE_NAMES: tuple[str, ...] = (
    "warehouses",
    "products",
    "inventory",
    "orders",
    "order_items",
)

EXPECTED_COLUMNS: dict[str, list[str]] = {
    "warehouses": ["warehouse_id", "city", "capacity"],
    "products": ["product_id", "name", "category", "unit_price", "is_active"],
    "inventory": ["warehouse_id", "product_id", "stock_qty"],
    "orders": [
        "order_id",
        "customer_id",
        "warehouse_id",
        "status",
        "created_date",
        "shipped_date",
        "discount_pct",
    ],
    "order_items": ["order_id", "product_id", "qty", "unit_price_at_order"],
}

CATEGORIES: tuple[str, ...] = ("Electronics", "Home", "Fashion", "Sports")
CITIES: tuple[str, ...] = ("Hanoi", "HCMC", "DaNang")


def get_schema_ddl() -> str:
    """Trả về chuỗi DDL chuẩn của 5 bảng (warehouses, products, inventory, orders, order_items)."""
    return """CREATE TABLE warehouses (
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
    created_date TEXT NOT NULL,
    shipped_date TEXT,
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
);"""


def _ship_date(created: str, rng: random.Random) -> str:
    base = datetime.date.fromisoformat(created)
    return (base + datetime.timedelta(days=rng.randint(1, 5))).isoformat()


def init_db(seed: int, hidden: bool = False) -> sqlite3.Connection:
    """Khởi tạo SQLite :memory: theo seed; hidden=True sinh Snapshot B với các ca biên."""
    rng = random.Random(seed)
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(get_schema_ddl())

    # 1. Warehouses: Snapshot A có 5 kho (WH05 không có đơn completed),
    # Snapshot B có 6 kho (WH06 không có đơn completed) và xoay vòng thành phố.
    if not hidden:
        wh_cities = ["Hanoi", "HCMC", "DaNang", "Hanoi", "HCMC"]
    else:
        wh_cities = ["HCMC", "DaNang", "Hanoi", "HCMC", "DaNang", "Hanoi"]

    warehouses: list[tuple[str, str, int]] = []
    for i, city in enumerate(wh_cities, start=1):
        wh_id = f"WH{i:02d}"
        cap = rng.randint(900, 2800) + (400 if hidden else 0)
        warehouses.append((wh_id, city, cap))
    conn.executemany("INSERT INTO warehouses VALUES (?, ?, ?)", warehouses)

    active_whs = [w[0] for w in warehouses[:-1]]
    empty_rev_wh = warehouses[-1][0]
    city_to_wh: dict[str, str] = {}
    for wh_id, city, _ in warehouses[:-1]:
        city_to_wh.setdefault(city, wh_id)

    # 2. Products: 5 SP/danh mục ở A (20 SP), 6 SP/danh mục ở B (24 SP).
    # pos 0: rank 1; pos 1 & pos 2: đồng hạng rank 2; pos 3: rank 3;
    # pos 4 (và pos 5 ở B): chưa từng nằm trong đơn completed (bẫy M2 & M3).
    per_cat = 6 if hidden else 5
    base_names = {
        "Electronics": ["USB-C Hub", "Mechanical Keyboard", "Wireless Mouse", "27in Monitor", "Webcam HD", "NVMe Dock"],
        "Home": ["Air Purifier", "Desk Lamp", "Ceramic Kettle", "Vacuum Mini", "Coffee Grinder", "Smart Plug"],
        "Fashion": ["Canvas Tote", "Linen Shirt", "Running Cap", "Leather Belt", "Wool Scarf", "Denim Jacket"],
        "Sports": ["Yoga Mat", "Jump Rope", "Steel Bottle", "Resistance Band", "Foam Roller", "Cycling Glove"],
    }
    products: list[tuple[str, str, str, float, int]] = []
    cat_products: dict[str, list[str]] = {c: [] for c in CATEGORIES}
    price_map: dict[str, float] = {}
    inactive_prods: list[str] = []
    unsold_prods: list[str] = []

    p_idx = 1
    for c_idx, cat in enumerate(CATEGORIES):
        for pos in range(per_cat):
            pid = f"P{p_idx:03d}"
            p_idx += 1
            base_name = base_names[cat][pos]
            if hidden:
                base_name = f"{base_name} Pro"
            # Tạo 1 sản phẩm giá vừa/cao ở pos 0,1,2 và giá vừa ở pos 3,4
            price = round(rng.uniform(45.0, 220.0) if pos < 3 else rng.uniform(25.0, 95.0), 2)
            # Đảm bảo mọi danh mục đều có cả active=1 và active=0
            if pos == 4:
                is_active = 0 if (c_idx % 2 == 0 or hidden) else 1
            elif pos == 3:
                is_active = 0 if (c_idx % 2 == 1 and not hidden) else 1
            elif pos == 5:
                is_active = 0 if c_idx % 2 == 1 else 1
            else:
                is_active = 1
            products.append((pid, base_name, cat, price, is_active))
            cat_products[cat].append(pid)
            price_map[pid] = price
            if is_active == 0:
                inactive_prods.append(pid)
            if pos >= 4:
                unsold_prods.append(pid)

    conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?)", products)

    # 3. Orders & Order Items
    orders: list[tuple[str, str, str, str, str, str | None, float]] = []
    order_items: list[tuple[str, str, int, float]] = []
    order_seq = 1

    def next_oid() -> str:
        nonlocal order_seq
        oid = f"ORD{order_seq:04d}"
        order_seq += 1
        return oid

    def hist_price(pid: str, force_diff: bool = False) -> float:
        factors = [0.85, 0.9, 1.1, 1.15] if force_diff else [0.85, 0.9, 1.0, 1.1, 1.15]
        return round(price_map[pid] * rng.choice(factors), 2)

    # Theo dõi tổng số lượng bán completed cho pos 0..3 của mỗi category
    completed_qty: dict[str, int] = {pid: 0 for c in CATEGORIES for pid in cat_products[c][:4]}

    # 3a. Đơn completed phủ đủ 11 tháng (2025-01..2025-11) và 3 thành phố cho S3, S4, M4
    # VIP customers: C001, C002 (>= 3000.0). Non-VIP trap: C003 (< 700.0 completed, > 5000 cancelled).
    # City spread customers: C004..C009 (low/mid/high spend in >= 2025-05-01 for every city).
    vip_dates = [
        ("C001", "Hanoi", "2025-01-14"),
        ("C001", "HCMC", "2025-03-18"),
        ("C001", "DaNang", "2025-06-10"),
        ("C001", "Hanoi", "2025-09-22"),
        ("C002", "HCMC", "2025-02-11"),
        ("C002", "DaNang", "2025-05-16"),
        ("C002", "Hanoi", "2025-08-19"),
        ("C002", "HCMC", "2025-11-05"),
    ]
    for idx_v, (cust, city, cdate) in enumerate(vip_dates):
        oid = next_oid()
        wh_id = city_to_wh[city]
        disc = rng.choice([0.0, 5.0, 10.0])
        orders.append((oid, cust, wh_id, "completed", cdate, _ship_date(cdate, rng), disc))
        cat = CATEGORIES[idx_v % len(CATEGORIES)]
        pid_a = cat_products[cat][0]
        pid_b = cat_products[cat][1]
        q_a = rng.randint(6, 9) + (2 if hidden else 0)
        q_b = rng.randint(4, 6)
        completed_qty[pid_a] += q_a
        completed_qty[pid_b] += q_b
        # Bảo đảm unit_price_at_order cao đủ VIP >= 3000 và chênh giá gốc
        order_items.append((oid, pid_a, q_a, round(max(120.0, price_map[pid_a]) * 1.12, 2)))
        order_items.append((oid, pid_b, q_b, round(max(95.0, price_map[pid_b]) * 0.92, 2)))

    # Thêm các tháng còn thiếu trong 2025-01..2025-11 (tháng 4, 7, 10) và phân tầng khách hàng mỗi thành phố cho S3
    city_customers = {
        "Hanoi": [("C004", "2025-04-08", 4, 0), ("C005", "2025-05-20", 1, 2), ("C006", "2025-07-12", 2, 3)],
        "HCMC": [("C007", "2025-04-21", 4, 1), ("C008", "2025-06-14", 1, 3), ("C009", "2025-10-09", 2, 0)],
        "DaNang": [("C010", "2025-05-12", 4, 2), ("C011", "2025-07-24", 1, 3), ("C012", "2025-10-18", 2, 1)],
    }
    for c_idx, (city, entries) in enumerate(city_customers.items()):
        wh_id = city_to_wh[city]
        for cust, cdate, qty_val, prod_pos in entries:
            oid = next_oid()
            disc = 0.0 if qty_val >= 4 else rng.choice([10.0, 15.0])
            orders.append((oid, cust, wh_id, "completed", cdate, _ship_date(cdate, rng), disc))
            cat = CATEGORIES[(c_idx + prod_pos) % len(CATEGORIES)]
            pid = cat_products[cat][prod_pos]
            completed_qty[pid] += qty_val
            # Khách hàng đầu tiên của mỗi thành phố có giá cao hơn rõ để vượt trung bình thành phố
            p_unit = round(price_map[pid] * (1.8 if qty_val >= 4 else 0.75), 2)
            order_items.append((oid, pid, qty_val, p_unit))

    # Non-VIP trap C003: 1 đơn completed rất nhỏ (< 200)
    oid_c3 = next_oid()
    cheap_pid = min((p for c in CATEGORIES for p in cat_products[c][:4]), key=lambda x: price_map[x])
    orders.append((oid_c3, "C003", active_whs[0], "completed", "2025-05-03", "2025-05-05", 15.0))
    order_items.append((oid_c3, cheap_pid, 1, round(price_map[cheap_pid] * 0.85, 2)))
    completed_qty[cheap_pid] += 1

    # 3b. Cân bằng exact tie cho S2: pos 0 (Q1) > pos 1 (Q2) == pos 2 (Q2) > pos 3 (Q3) > 0
    # Gắn phần bù vào các đơn completed mới cho khách C001 / C002 (VIPs, không làm lệch S3/C003)
    for c_idx, cat in enumerate(CATEGORIES):
        p0, p1, p2, p3 = cat_products[cat][:4]
        q3_target = max(completed_qty[p3], rng.randint(2, 4) + (1 if hidden else 0))
        q2_target = max(completed_qty[p1], completed_qty[p2], q3_target + rng.randint(3, 5))
        q1_target = max(completed_qty[p0], q2_target + rng.randint(3, 6))

        targets = [(p0, q1_target), (p1, q2_target), (p2, q2_target), (p3, q3_target)]
        deltas = [(pid, tgt - completed_qty[pid]) for pid, tgt in targets if tgt > completed_qty[pid]]
        if deltas:
            oid = next_oid()
            cust = "C001" if c_idx % 2 == 0 else "C002"
            wh_id = active_whs[c_idx % len(active_whs)]
            cdate = f"2025-{(c_idx * 2 + 2):02d}-15"
            orders.append((oid, cust, wh_id, "completed", cdate, _ship_date(cdate, rng), 5.0))
            for pid, d_qty in deltas:
                order_items.append((oid, pid, d_qty, hist_price(pid, force_diff=True)))
                completed_qty[pid] += d_qty

    # 3c. Đơn cancelled & returned (bao gồm ở empty_rev_wh, sản phẩm chưa bán unsold_prods, và khách C003)
    for idx_u, upid in enumerate(unsold_prods):
        oid = next_oid()
        st = "cancelled" if idx_u % 2 == 0 else "returned"
        wh_id = empty_rev_wh if idx_u == 0 else active_whs[idx_u % len(active_whs)]
        cust = "C003" if idx_u < 2 else f"C0{(4 + idx_u % 6):02d}"
        cdate = f"2025-{(idx_u % 9) + 1:02d}-{(10 + idx_u) % 27 + 1:02d}"
        sdate = None if st == "cancelled" else _ship_date(cdate, rng)
        orders.append((oid, cust, wh_id, st, cdate, sdate, 0.0))
        # C003 có đơn cancelled/returned giá trị cực lớn (> 5000) để bẫy ai quên lọc status='completed' ở M4
        u_price = 1800.0 if cust == "C003" else hist_price(upid, force_diff=True)
        order_items.append((oid, upid, 3 if cust == "C003" else rng.randint(1, 3), u_price))

    # Thêm 1 đơn cancelled nữa tại empty_rev_wh để bảo đảm empty_rev_wh có dữ liệu nhưng revenue completed = 0
    oid_ew = next_oid()
    orders.append((oid_ew, "C003", empty_rev_wh, "cancelled", "2025-08-08", None, 0.0))
    order_items.append((oid_ew, cat_products["Electronics"][0], 2, 1200.0))

    # 3d. Đơn pending quá hạn cho M1 (mọi cutoff_date >= '2025-04-01' đều trúng ít nhất 2 đơn,
    # và có cả đơn ở tháng 04, 05 để phân biệt các cutoff_date '2025-04-01', '2025-05-01', '2025-06-01').
    m1_pairs_need_inv: set[tuple[str, str]] = set()
    overdue_specs = [
        ("C004", active_whs[0], "2025-02-10", cat_products["Electronics"][0], 3),
        ("C005", active_whs[0], "2025-03-05", cat_products["Electronics"][0], 4),  # cùng (WH01, P001) lần 2 -> bẫy SUM(qty)!
        ("C006", active_whs[1], "2025-03-19", cat_products["Home"][0], 2),
        ("C007", active_whs[2], "2025-04-14", cat_products["Fashion"][0], 3),
        ("C008", active_whs[1], "2025-05-18", cat_products["Sports"][0], 2),
    ]
    if hidden:
        overdue_specs.append(("C009", active_whs[3], "2025-03-25", cat_products["Home"][1], 5))

    for cust, wh_id, cdate, pid, q in overdue_specs:
        oid = next_oid()
        orders.append((oid, cust, wh_id, "pending", cdate, None, 0.0))
        order_items.append((oid, pid, q, hist_price(pid)))
        m1_pairs_need_inv.add((wh_id, pid))

    # 3e. Đơn pending gần đây (2025-10..2025-11) cho M4, M3, S5 và bẫy M2
    # M4: VIP C001 (discount 0 và 25), VIP C002 (discount 5), Non-VIP C003 (discount 0)
    m4_pending = [
        ("C001", active_whs[0], "2025-10-12", 0.0, cat_products["Electronics"][1], 1),
        ("C001", active_whs[1], "2025-10-18", 25.0, cat_products["Home"][1], 1),
        ("C002", active_whs[2], "2025-11-02", 5.0, cat_products["Fashion"][1], 1),
        ("C003", active_whs[0], "2025-11-04", 0.0, cat_products["Sports"][1], 1),
    ]
    for cust, wh_id, cdate, disc, pid, q in m4_pending:
        oid = next_oid()
        orders.append((oid, cust, wh_id, "pending", cdate, None, disc))
        order_items.append((oid, pid, q, hist_price(pid)))

    # S5: tại mỗi kho WH01, WH02, WH03 có 1 SP thiếu hàng (có inventory nhỏ hơn pending_qty)
    # và 1 SP chưa có dòng inventory nào (LEFT JOIN + COALESCE).
    s5_low_pairs: dict[tuple[str, str], int] = {}
    s5_missing_inv_pairs: set[tuple[str, str]] = set()
    for w_idx, wh_id in enumerate(["WH01", "WH02", "WH03"]):
        cat_low = CATEGORIES[w_idx % len(CATEGORIES)]
        cat_miss = CATEGORIES[(w_idx + 1) % len(CATEGORIES)]
        pid_low = cat_products[cat_low][2]
        pid_miss = cat_products[cat_miss][2]
        oid_s5 = next_oid()
        cdate = f"2025-11-{10 + w_idx:02d}"
        orders.append((oid_s5, f"C0{7 + w_idx:02d}", wh_id, "pending", cdate, None, 0.0))
        qty_low = 7 + w_idx + (2 if hidden else 0)
        qty_miss = 4 + w_idx + (1 if hidden else 0)
        order_items.append((oid_s5, pid_low, qty_low, hist_price(pid_low)))
        order_items.append((oid_s5, pid_miss, qty_miss, hist_price(pid_miss)))
        s5_low_pairs[(wh_id, pid_low)] = 2  # stock_qty = 2 < qty_low
        s5_missing_inv_pairs.add((wh_id, pid_miss))

    # M3: 1 cặp (WH01, p_inactive_keep) có stock_qty=0 VÀ có đơn pending tại WH01 (PHẢI GIỮ),
    # 1 cặp (WH02, p_inactive_keep) có stock_qty=0 KHÔNG có đơn pending tại WH02 (PHẢI XÓA -> bẫy quên check warehouse_id),
    # và thêm 1-2 cặp (WH03/WH04, p_inactive_del) stock_qty=0 không có đơn pending (PHẢI XÓA).
    p_keep = inactive_prods[0]
    p_del_2 = inactive_prods[1] if len(inactive_prods) > 1 else inactive_prods[0]
    oid_m3 = next_oid()
    orders.append((oid_m3, "C006", "WH01", "pending", "2025-11-20", None, 0.0))
    order_items.append((oid_m3, p_keep, 1, hist_price(p_keep)))

    # Thêm 1 đơn pending chứa 1 sản phẩm unsold (pos 4) tại WH04 để M2 vẫn phải discount nó
    oid_m2_trap = next_oid()
    orders.append((oid_m2_trap, "C005", active_whs[-1], "pending", "2025-11-22", None, 0.0))
    order_items.append((oid_m2_trap, unsold_prods[0], 2, hist_price(unsold_prods[0])))

    conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)", orders)
    conn.executemany("INSERT INTO order_items VALUES (?, ?, ?, ?)", order_items)

    # 4. Inventory:
    # - Đảm bảo mọi cặp trong m1_pairs_need_inv đều có stock_qty >= 5
    # - Áp giá trị S5 (stock_qty = 2 cho s5_low_pairs; BỎ QUA s5_missing_inv_pairs)
    # - Áp giá trị M3: (WH01, p_keep) = 0 (keep), (WH02, p_keep) = 0 (delete),
    #   (WH03, p_del_2) = 0 (delete), và (WH01, active_prod) = 0 (keep vì is_active=1).
    m3_zero_pairs = {("WH01", p_keep), ("WH02", p_keep), ("WH03", p_del_2)}
    if hidden and len(inactive_prods) > 2:
        m3_zero_pairs.add(("WH04", inactive_prods[2]))
    active_zero_pair = ("WH01", cat_products["Electronics"][0])
    # Không để active_zero_pair trùng m1_pairs_need_inv
    if active_zero_pair in m1_pairs_need_inv:
        active_zero_pair = ("WH02", cat_products["Electronics"][0])

    inventory_rows: list[tuple[str, str, int]] = []
    all_wh_ids = [w[0] for w in warehouses]
    all_p_ids = [p[0] for p in products]

    for wh_id in all_wh_ids:
        for pid in all_p_ids:
            pair = (wh_id, pid)
            if pair in s5_missing_inv_pairs:
                continue
            if pair in s5_low_pairs:
                qty = s5_low_pairs[pair]
            elif pair in m3_zero_pairs or pair == active_zero_pair:
                qty = 0
            elif pair in m1_pairs_need_inv:
                qty = rng.randint(8, 25)
            else:
                # Chừa vài ô trống ngẫu nhiên (không ảnh hưởng M1/M3/S5) để DB tự nhiên
                if rng.random() < 0.15:
                    continue
                qty = rng.randint(12, 60)
            inventory_rows.append((wh_id, pid, qty))

    conn.executemany("INSERT INTO inventory VALUES (?, ?, ?)", inventory_rows)
    conn.commit()
    return conn


def get_sample_rows_text(conn: sqlite3.Connection, limit: int = 3) -> str:
    """Trích tối đa `limit` dòng mỗi bảng từ Snapshot A thành text đưa vào prompt."""
    sections: list[str] = []
    for table in TABLE_NAMES:
        cur = conn.execute(f"SELECT * FROM {table} LIMIT ?", (limit,))
        cols = [desc[0] for desc in cur.description]
        rows = cur.fetchall()
        lines = [f"### Bảng `{table}` ({', '.join(cols)})"]
        if not rows:
            lines.append("(trống)")
        else:
            for row in rows:
                lines.append(repr(row))
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def _norm_dump_val(val: Any) -> Any:
    if isinstance(val, bool):
        return int(val)
    if isinstance(val, float):
        rounded = round(val, 2)
        return 0.0 if rounded == 0.0 else rounded
    return val


def _row_sort_key(row: tuple[Any, ...]) -> tuple[tuple[int, str, Any], ...]:
    return tuple(
        (0, "", "") if v is None else (1, type(v).__name__, v)
        for v in row
    )


def dump_db_state(conn: sqlite3.Connection) -> dict[str, list[tuple[Any, ...]]]:
    """Dump toàn bộ dữ liệu 5 bảng theo thứ tự chuẩn hóa để so sánh Full DB Diff."""
    state: dict[str, list[tuple[Any, ...]]] = {}
    for table in TABLE_NAMES:
        cur = conn.execute(f"SELECT * FROM {table}")
        rows = [tuple(_norm_dump_val(v) for v in r) for r in cur.fetchall()]
        rows.sort(key=_row_sort_key)
        state[table] = rows
    return state


def check_invariants(conn: sqlite3.Connection) -> tuple[bool, str]:
    """Kiểm tra toàn vẹn dữ liệu và business invariants sau MUTATION."""
    try:
        existing_tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        for table in TABLE_NAMES:
            if table not in existing_tables:
                return False, f"Missing required table `{table}`"
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
            if cols != EXPECTED_COLUMNS[table]:
                return False, f"Schema changed on `{table}`: got {cols}"

        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        if integrity != [("ok",)]:
            return False, f"Integrity check failed: {integrity}"

        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            return False, f"Foreign key violations: {fk_violations[:3]}"

        checks = [
            ("SELECT COUNT(*) FROM warehouses WHERE capacity IS NULL OR capacity <= 0", "warehouses.capacity <= 0"),
            ("SELECT COUNT(*) FROM products WHERE unit_price IS NULL OR unit_price <= 0", "products.unit_price <= 0"),
            ("SELECT COUNT(*) FROM products WHERE is_active NOT IN (0, 1)", "products.is_active invalid"),
            ("SELECT COUNT(*) FROM inventory WHERE stock_qty IS NULL OR stock_qty < 0", "inventory.stock_qty < 0"),
            ("SELECT COUNT(*) FROM orders WHERE discount_pct IS NULL OR discount_pct < 0 OR discount_pct > 100", "orders.discount_pct out of [0, 100]"),
            ("SELECT COUNT(*) FROM orders WHERE status NOT IN ('pending', 'completed', 'cancelled', 'returned')", "orders.status invalid"),
            ("SELECT COUNT(*) FROM order_items WHERE qty IS NULL OR qty <= 0", "order_items.qty <= 0"),
            ("SELECT COUNT(*) FROM order_items WHERE unit_price_at_order IS NULL OR unit_price_at_order <= 0", "order_items.unit_price_at_order <= 0"),
        ]
        for query, msg in checks:
            cnt = conn.execute(query).fetchone()[0]
            if cnt > 0:
                return False, f"Invariant violated: {msg} ({cnt} rows)"
    except sqlite3.Error as exc:
        return False, f"Invariant check SQLite error: {exc}"

    return True, "OK"
