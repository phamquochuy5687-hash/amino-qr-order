"""Quản lý cơ sở dữ liệu (SQLite nội bộ hoặc PostgreSQL Cloud), dữ liệu mẫu và nghiệp vụ POS/QR Order."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

from utils import (
    ensure_dir,
    hash_pin,
    now_iso,
    safe_json_loads,
    slugify_table_code,
    today_date,
)

DEFAULT_SETTINGS = {
    "shop_name": "AMINO",
    "shop_subtitle": "Sữa hạt - Cà phê - Matcha - Cacao",
    "shop_address": "",
    "shop_phone": "",
    "bank_code": "",
    "bank_account": "",
    "bank_owner": "",
    "vietqr_template": "compact2",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "ntfy_topic": "",
    "public_base_url": "",
    "auto_accept_order": "0",
    "sound_enabled": "1",
    "wifi_name": "",
    "wifi_password": "",
}

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        icon TEXT NOT NULL DEFAULT '☕',
        sort_order INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS menu_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        category_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        price INTEGER NOT NULL DEFAULT 0,
        image_url TEXT NOT NULL DEFAULT '',
        is_available INTEGER NOT NULL DEFAULT 1,
        has_size INTEGER NOT NULL DEFAULT 0,
        sizes_json TEXT NOT NULL DEFAULT '[]',
        has_ice_sugar INTEGER NOT NULL DEFAULT 1,
        allow_toppings INTEGER NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS toppings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        price INTEGER NOT NULL DEFAULT 0,
        is_available INTEGER NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tables (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        area TEXT NOT NULL DEFAULT 'Tầng 1',
        status TEXT NOT NULL DEFAULT 'empty',
        current_session_id INTEGER,
        sort_order INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS table_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_token TEXT NOT NULL UNIQUE,
        table_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        discount_type TEXT NOT NULL DEFAULT 'none',
        discount_value INTEGER NOT NULL DEFAULT 0,
        payment_method TEXT NOT NULL DEFAULT 'none',
        subtotal INTEGER NOT NULL DEFAULT 0,
        total_amount INTEGER NOT NULL DEFAULT 0,
        note TEXT NOT NULL DEFAULT '',
        opened_at TEXT NOT NULL,
        closed_at TEXT,
        FOREIGN KEY (table_id) REFERENCES tables(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id INTEGER NOT NULL,
        table_id INTEGER NOT NULL,
        order_code TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'customer',
        status TEXT NOT NULL DEFAULT 'pending',
        note TEXT NOT NULL DEFAULT '',
        total_amount INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        FOREIGN KEY (session_id) REFERENCES table_sessions(id) ON DELETE CASCADE,
        FOREIGN KEY (table_id) REFERENCES tables(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS order_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER NOT NULL,
        menu_item_id INTEGER,
        item_name TEXT NOT NULL,
        unit_price INTEGER NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 1,
        size_name TEXT NOT NULL DEFAULT '',
        sugar_level TEXT NOT NULL DEFAULT '',
        ice_level TEXT NOT NULL DEFAULT '',
        toppings_json TEXT NOT NULL DEFAULT '[]',
        note TEXT NOT NULL DEFAULT '',
        line_total INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS service_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        table_id INTEGER NOT NULL,
        session_id INTEGER,
        request_type TEXT NOT NULL,
        message TEXT NOT NULL DEFAULT '',
        payment_method TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'open',
        created_at TEXT NOT NULL,
        resolved_at TEXT,
        FOREIGN KEY (table_id) REFERENCES tables(id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS uploaded_files (
        filename TEXT PRIMARY KEY,
        content_type TEXT NOT NULL,
        data_base64 TEXT NOT NULL,
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_orders_session ON orders(session_id)",
    "CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_status ON table_sessions(status, closed_at)",
    "CREATE INDEX IF NOT EXISTS idx_requests_status ON service_requests(status)",
]


def translate_sql_for_postgres(sql: str) -> str:
    """Chuyển câu lệnh SQLite chuẩn sang cú pháp PostgreSQL an toàn (giữ nguyên chuỗi trong dấu nháy đơn)."""
    pg_sql = re.sub(r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT", "SERIAL PRIMARY KEY", sql, flags=re.IGNORECASE)
    out: list[str] = []
    in_quote = False
    i = 0
    while i < len(pg_sql):
        ch = pg_sql[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < len(pg_sql) and pg_sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class _PostgresConnectionAdapter:
    """Bọc kết nối psycopg để dùng chung API .execute(...) giống sqlite3."""

    def __init__(self, raw_conn: Any) -> None:
        self._conn = raw_conn

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> Any:
        pg_sql = translate_sql_for_postgres(sql)
        cur = self._conn.cursor()
        cur.execute(pg_sql, tuple(params) if params else None)
        return cur

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()


class Database:
    """Lớp truy xuất và xử lý nghiệp vụ trên SQLite (local) hoặc PostgreSQL (cloud)."""

    def __init__(self, db_path: str, database_url: str | None = None) -> None:
        self.db_path = db_path
        raw_url = (database_url if database_url is not None else os.environ.get("DATABASE_URL", "")).strip()
        if raw_url.startswith("postgres://"):
            raw_url = "postgresql://" + raw_url[len("postgres://") :]
        self.database_url = raw_url
        self.is_postgres = self.database_url.startswith("postgresql://")

        if not self.is_postgres:
            ensure_dir(os.path.dirname(db_path))

        self.init_schema()
        self.seed_defaults()

    @contextmanager
    def connect(self) -> Iterator[Any]:
        if self.is_postgres:
            import psycopg
            from psycopg.rows import dict_row

            raw_conn = psycopg.connect(self.database_url, connect_timeout=15, row_factory=dict_row)
            conn: Any = _PostgresConnectionAdapter(raw_conn)
        else:
            conn = sqlite3.connect(self.db_path, timeout=15, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")

        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _insert_and_get_id(self, conn: Any, sql: str, params: tuple[Any, ...] = ()) -> int:
        if self.is_postgres:
            cur = conn.execute(f"{sql.rstrip()} RETURNING id", params)
            return int(cur.fetchone()["id"])
        cur = conn.execute(sql, params)
        return int(cur.lastrowid)

    def init_schema(self) -> None:
        with self.connect() as conn:
            if not self.is_postgres:
                conn.execute("PRAGMA journal_mode = WAL")
            for stmt in SCHEMA_STATEMENTS:
                conn.execute(stmt)

    def seed_defaults(self) -> None:
        with self.connect() as conn:
            secret_row = conn.execute("SELECT value FROM settings WHERE key = 'auth_secret'").fetchone()
            if not secret_row:
                secret = secrets.token_hex(32)
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('auth_secret', ?) ON CONFLICT (key) DO NOTHING",
                    (secret,),
                )
            else:
                secret = secret_row["value"]

            pin_row = conn.execute("SELECT value FROM settings WHERE key = 'admin_pin_hash'").fetchone()
            if not pin_row:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('admin_pin_hash', ?) ON CONFLICT (key) DO NOTHING",
                    (hash_pin("1234", secret),),
                )

            for key, val in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO NOTHING",
                    (key, val),
                )

            cat_count = conn.execute("SELECT COUNT(*) AS c FROM categories").fetchone()["c"]
            if cat_count > 0:
                return

            categories = [
                ("Cà phê", "☕", 1),
                ("Matcha / Cacao", "🍵", 2),
                ("Trà / Trà sữa", "🧋", 3),
                ("Sữa chua", "🍧", 4),
            ]
            cat_ids: dict[str, int] = {}
            for name, icon, order_idx in categories:
                cat_ids[name] = self._insert_and_get_id(
                    conn,
                    "INSERT INTO categories (name, icon, sort_order) VALUES (?, ?, ?)",
                    (name, icon, order_idx),
                )

            toppings = [
                ("Trân châu trắng", 5000, 1),
                ("Trân châu đen", 5000, 2),
                ("Nha đam", 5000, 3),
                ("Kem muối", 5000, 4),
                ("Kem dẻ cười", 7000, 5),
                ("Oreo vụn", 5000, 6),
            ]
            for name, price, order_idx in toppings:
                conn.execute(
                    "INSERT INTO toppings (name, price, sort_order) VALUES (?, ?, ?)",
                    (name, price, order_idx),
                )

            # Quy tắc menu AMINO: tăng thêm 1 size +5k (tùy món)
            sizes_ml = json.dumps(
                [{"name": "M", "price_delta": 0}, {"name": "L", "price_delta": 5000}],
                ensure_ascii=False,
            )

            now = now_iso()
            sample_items = [
                # CÀ PHÊ
                (cat_ids["Cà phê"], "Cà phê sữa", "Cà phê phin đậm đà kết hợp sữa đặc béo ngậy", 15000, 1, sizes_ml, 1, 0, 1),
                (cat_ids["Cà phê"], "Cà phê muối", "Cà phê đậm vị phủ lớp kem muối béo mặn nhẹ", 20000, 1, sizes_ml, 1, 0, 2),
                (cat_ids["Cà phê"], "Bạc xỉu", "Nhiều sữa thơm béo, vị cà phê dịu nhẹ", 20000, 1, sizes_ml, 1, 0, 3),
                (cat_ids["Cà phê"], "Cà phê hạnh nhân", "Cà phê kết hợp sữa hạt hạnh nhân bùi thơm", 25000, 1, sizes_ml, 1, 0, 4),
                # MATCHA / CACAO
                (cat_ids["Matcha / Cacao"], "Matcha latte", "Matcha thanh mát hòa quyện cùng sữa tươi", 20000, 1, sizes_ml, 1, 1, 1),
                (cat_ids["Matcha / Cacao"], "Cacao latte", "Cacao nguyên chất béo thơm sánh mịn", 20000, 1, sizes_ml, 1, 1, 2),
                (cat_ids["Matcha / Cacao"], "Matcha kem muối", "Matcha đậm vị phủ lớp kem muối mặn béo", 25000, 1, sizes_ml, 1, 1, 3),
                (cat_ids["Matcha / Cacao"], "Cacao kem muối", "Cacao thơm nồng phủ lớp kem muối béo ngậy", 25000, 1, sizes_ml, 1, 1, 4),
                (cat_ids["Matcha / Cacao"], "Matcha xoài", "Matcha thanh vị hòa quyện mứt xoài chín ngọt dịu", 25000, 1, sizes_ml, 1, 1, 5),
                (cat_ids["Matcha / Cacao"], "Matcha dâu", "Tầng dâu tây chua ngọt kết hợp matcha tươi mát", 25000, 1, sizes_ml, 1, 1, 6),
                (cat_ids["Matcha / Cacao"], "Matcha oreo", "Matcha béo ngậy kết hợp bánh Oreo giòn tan", 25000, 1, sizes_ml, 1, 1, 7),
                (cat_ids["Matcha / Cacao"], "Matcha caramel", "Matcha thơm lừng cùng sốt caramel ngọt dịu", 25000, 1, sizes_ml, 1, 1, 8),
                (cat_ids["Matcha / Cacao"], "Coco matcha", "Nước cốt dừa / dừa tươi thanh mát cùng matcha", 25000, 1, sizes_ml, 1, 1, 9),
                (cat_ids["Matcha / Cacao"], "Cacao bạc hà", "Cacao đậm đà kết hợp hương bạc hà mát lạnh", 25000, 1, sizes_ml, 1, 1, 10),
                # TRÀ / TRÀ SỮA
                (cat_ids["Trà / Trà sữa"], "Trà chanh", "Trà thanh mát pha chanh tươi giải nhiệt", 10000, 1, sizes_ml, 1, 1, 1),
                (cat_ids["Trà / Trà sữa"], "Trà tắc", "Trà thơm dịu vị tắc chua ngọt sảng khoái", 10000, 1, sizes_ml, 1, 1, 2),
                (cat_ids["Trà / Trà sữa"], "Chanh nha đam", "Trà chanh giải nhiệt kết hợp nha đam giòn mát", 15000, 1, sizes_ml, 1, 1, 3),
                (cat_ids["Trà / Trà sữa"], "Tắc nha đam", "Trà tắc thơm lừng thêm topping nha đam giòn", 15000, 1, sizes_ml, 1, 1, 4),
                (cat_ids["Trà / Trà sữa"], "Trà tắc xí muội", "Chua mặn ngọt hài hòa kích thích vị giác", 15000, 1, sizes_ml, 1, 1, 5),
                (cat_ids["Trà / Trà sữa"], "Thanh yên chanh dây", "Thanh yên kết hợp chanh dây thơm mát", 15000, 1, sizes_ml, 1, 1, 6),
                (cat_ids["Trà / Trà sữa"], "Thanh nhài dẻ cười", "Trà nhài thanh tao kết hợp hương hạt dẻ cười", 25000, 1, sizes_ml, 1, 1, 7),
                (cat_ids["Trà / Trà sữa"], "Nhài sữa kem dẻ cười", "Trà sữa nhài phủ lớp kem dẻ cười béo bùi", 25000, 1, sizes_ml, 1, 1, 8),
                (cat_ids["Trà / Trà sữa"], "Lục trà sữa xoài", "Lục trà sữa thơm mát vị xoài chín", 25000, 1, sizes_ml, 1, 1, 9),
                (cat_ids["Trà / Trà sữa"], "Lục trà sữa dâu", "Lục trà sữa thanh ngọt hòa quyện dâu tây", 25000, 1, sizes_ml, 1, 1, 10),
                # SỮA CHUA
                (cat_ids["Sữa chua"], "Sữa chua đánh đá", "Sữa chua dẻo mịn đánh đá mát lạnh", 20000, 1, sizes_ml, 1, 1, 1),
                (cat_ids["Sữa chua"], "Sữa chua việt quất", "Sữa chua kết hợp sốt việt quất chua ngọt", 25000, 1, sizes_ml, 1, 1, 2),
                (cat_ids["Sữa chua"], "Sữa chua xoài", "Sữa chua mát lạnh cùng xoài chín thơm lừng", 25000, 1, sizes_ml, 1, 1, 3),
                (cat_ids["Sữa chua"], "Sữa chua đào", "Sữa chua dẻo mịn kết hợp đào ngọt thanh", 25000, 1, sizes_ml, 1, 1, 4),
                (cat_ids["Sữa chua"], "Sữa chua dâu", "Sữa chua hòa quyện sốt dâu tây tươi ngon", 25000, 1, sizes_ml, 1, 1, 5),
                (cat_ids["Sữa chua"], "Sữa chua chanh leo", "Sữa chua thanh mát vị chanh leo chua dịu", 25000, 1, sizes_ml, 1, 1, 6),
            ]
            for cat_id, name, desc, price, has_size, sizes_j, has_ice_sugar, allow_top, sort_idx in sample_items:
                conn.execute(
                    """
                    INSERT INTO menu_items
                    (category_id, name, description, price, is_available, has_size, sizes_json, has_ice_sugar, allow_toppings, sort_order, created_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)
                    """,
                    (cat_id, name, desc, price, has_size, sizes_j, has_ice_sugar, allow_top, sort_idx, now),
                )

            for i in range(1, 9):
                conn.execute(
                    "INSERT INTO tables (code, name, area, sort_order) VALUES (?, ?, 'Tầng 1', ?)",
                    (f"ban-{i:02d}", f"Bàn {i:02d}", i),
                )
            for i in range(9, 11):
                conn.execute(
                    "INSERT INTO tables (code, name, area, sort_order) VALUES (?, ?, 'Ngoài trời', ?)",
                    (f"ban-{i:02d}", f"Bàn {i:02d}", i),
                )
            conn.execute(
                "INSERT INTO tables (code, name, area, sort_order) VALUES ('mang-ve', 'Mang về', 'Quầy thu ngân', 99)"
            )

    # ---------------- Lưu trữ ảnh bền vững trong DB ----------------

    def save_uploaded_file(self, filename: str, content_type: str, data_b64: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO uploaded_files (filename, content_type, data_base64, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (filename) DO UPDATE SET content_type = excluded.content_type, data_base64 = excluded.data_base64
                """,
                (filename, content_type, data_b64, now_iso()),
            )

    def get_uploaded_file(self, filename: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT filename, content_type, data_base64 FROM uploaded_files WHERE filename=?",
                (filename,),
            ).fetchone()
            return dict(row) if row else None

    # ---------------- Cài đặt & Bảo mật ----------------

    def get_all_settings(self, include_secrets: bool = False) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        data = {r["key"]: r["value"] for r in rows}
        if not include_secrets:
            data.pop("auth_secret", None)
            data.pop("admin_pin_hash", None)
        return data

    def get_public_settings(self) -> dict[str, str]:
        all_s = self.get_all_settings(include_secrets=False)
        public_keys = (
            "shop_name",
            "shop_subtitle",
            "shop_address",
            "shop_phone",
            "bank_code",
            "bank_account",
            "bank_owner",
            "vietqr_template",
            "wifi_name",
            "wifi_password",
        )
        return {k: all_s.get(k, "") for k in public_keys}

    def get_auth_secret(self) -> str:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = 'auth_secret'").fetchone()
            return row["value"] if row else "fallback-secret"

    def verify_pin(self, pin: str) -> bool:
        with self.connect() as conn:
            secret = conn.execute("SELECT value FROM settings WHERE key = 'auth_secret'").fetchone()["value"]
            stored = conn.execute("SELECT value FROM settings WHERE key = 'admin_pin_hash'").fetchone()["value"]
        return hash_pin(pin.strip(), secret) == stored

    def update_settings(self, updates: dict[str, Any]) -> dict[str, str]:
        allowed_keys = set(DEFAULT_SETTINGS.keys())
        new_pin = str(updates.get("new_pin", "")).strip()
        with self.connect() as conn:
            for k, v in updates.items():
                if k in allowed_keys:
                    conn.execute(
                        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                        (k, str(v or "").strip()),
                    )
            if new_pin:
                if len(new_pin) < 4:
                    raise ValueError("Mã PIN mới phải có ít nhất 4 ký tự.")
                secret = conn.execute("SELECT value FROM settings WHERE key = 'auth_secret'").fetchone()["value"]
                conn.execute(
                    "UPDATE settings SET value = ? WHERE key = 'admin_pin_hash'",
                    (hash_pin(new_pin, secret),),
                )
        return self.get_all_settings(include_secrets=False)

    # ---------------- Thực đơn, Danh mục & Topping ----------------

    def get_public_menu(self) -> dict[str, Any]:
        with self.connect() as conn:
            categories = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, name, icon, sort_order FROM categories WHERE is_active = 1 ORDER BY sort_order, id"
                ).fetchall()
            ]
            items_rows = conn.execute(
                """
                SELECT m.*, c.name AS category_name
                FROM menu_items m
                JOIN categories c ON c.id = m.category_id
                WHERE c.is_active = 1
                ORDER BY c.sort_order, m.sort_order, m.id
                """
            ).fetchall()
            items = [self._serialize_menu_item(r) for r in items_rows]
            toppings = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, name, price, is_available, sort_order FROM toppings ORDER BY sort_order, id"
                ).fetchall()
            ]
        return {"categories": categories, "items": items, "toppings": toppings}

    @staticmethod
    def _serialize_menu_item(row: Any) -> dict[str, Any]:
        d = dict(row)
        d["sizes"] = safe_json_loads(d.pop("sizes_json", "[]"), [])
        d["is_available"] = bool(d["is_available"])
        d["has_size"] = bool(d["has_size"])
        d["has_ice_sugar"] = bool(d["has_ice_sugar"])
        d["allow_toppings"] = bool(d["allow_toppings"])
        return d

    def list_categories(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM categories ORDER BY sort_order, id").fetchall()
            return [dict(r) for r in rows]

    def save_category(self, payload: dict[str, Any], cat_id: int | None = None) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()
        if not name:
            raise ValueError("Tên danh mục không được để trống.")
        icon = str(payload.get("icon", "☕")).strip() or "☕"
        sort_order = int(payload.get("sort_order", 0) or 0)
        is_active = 1 if payload.get("is_active", True) else 0
        with self.connect() as conn:
            if cat_id is None:
                cat_id = self._insert_and_get_id(
                    conn,
                    "INSERT INTO categories (name, icon, sort_order, is_active) VALUES (?, ?, ?, ?)",
                    (name, icon, sort_order, is_active),
                )
            else:
                conn.execute(
                    "UPDATE categories SET name=?, icon=?, sort_order=?, is_active=? WHERE id=?",
                    (name, icon, sort_order, is_active, cat_id),
                )
            row = conn.execute("SELECT * FROM categories WHERE id=?", (cat_id,)).fetchone()
            return dict(row)

    def delete_category(self, cat_id: int) -> None:
        with self.connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) AS c FROM menu_items WHERE category_id=?", (cat_id,)).fetchone()["c"]
            if cnt > 0:
                raise ValueError("Danh mục đang có món ăn/đồ uống. Hãy xóa hoặc chuyển món sang danh mục khác trước.")
            conn.execute("DELETE FROM categories WHERE id=?", (cat_id,))

    def list_menu_items(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.*, c.name AS category_name
                FROM menu_items m
                LEFT JOIN categories c ON c.id = m.category_id
                ORDER BY c.sort_order, m.sort_order, m.id
                """
            ).fetchall()
            return [self._serialize_menu_item(r) for r in rows]

    def save_menu_item(self, payload: dict[str, Any], item_id: int | None = None) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()
        if not name:
            raise ValueError("Tên món không được để trống.")
        category_id = int(payload.get("category_id") or 0)
        if not category_id:
            raise ValueError("Vui lòng chọn danh mục cho món.")
        price = int(payload.get("price") or 0)
        if price < 0:
            raise ValueError("Giá món không hợp lệ.")
        description = str(payload.get("description", "")).strip()
        image_url = str(payload.get("image_url", "")).strip()
        is_available = 1 if payload.get("is_available", True) else 0
        has_size = 1 if payload.get("has_size", False) else 0
        has_ice_sugar = 1 if payload.get("has_ice_sugar", True) else 0
        allow_toppings = 1 if payload.get("allow_toppings", True) else 0
        sort_order = int(payload.get("sort_order", 0) or 0)

        sizes_raw = payload.get("sizes") or []
        sizes_clean = [
            {"name": str(s.get("name", "")).strip(), "price_delta": int(s.get("price_delta") or 0)}
            for s in sizes_raw
            if str(s.get("name", "")).strip()
        ]
        sizes_json = json.dumps(sizes_clean, ensure_ascii=False)

        with self.connect() as conn:
            if item_id is None:
                item_id = self._insert_and_get_id(
                    conn,
                    """
                    INSERT INTO menu_items
                    (category_id, name, description, price, image_url, is_available, has_size, sizes_json, has_ice_sugar, allow_toppings, sort_order, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        category_id, name, description, price, image_url, is_available,
                        has_size, sizes_json, has_ice_sugar, allow_toppings, sort_order, now_iso(),
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE menu_items
                    SET category_id=?, name=?, description=?, price=?, image_url=?, is_available=?,
                        has_size=?, sizes_json=?, has_ice_sugar=?, allow_toppings=?, sort_order=?
                    WHERE id=?
                    """,
                    (
                        category_id, name, description, price, image_url, is_available,
                        has_size, sizes_json, has_ice_sugar, allow_toppings, sort_order, item_id,
                    ),
                )
            row = conn.execute(
                "SELECT m.*, c.name AS category_name FROM menu_items m LEFT JOIN categories c ON c.id=m.category_id WHERE m.id=?",
                (item_id,),
            ).fetchone()
            return self._serialize_menu_item(row)

    def toggle_menu_item_availability(self, item_id: int, is_available: bool) -> dict[str, Any]:
        with self.connect() as conn:
            conn.execute("UPDATE menu_items SET is_available=? WHERE id=?", (1 if is_available else 0, item_id))
            row = conn.execute(
                "SELECT m.*, c.name AS category_name FROM menu_items m LEFT JOIN categories c ON c.id=m.category_id WHERE m.id=?",
                (item_id,),
            ).fetchone()
            if not row:
                raise ValueError("Không tìm thấy món.")
            return self._serialize_menu_item(row)

    def delete_menu_item(self, item_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM menu_items WHERE id=?", (item_id,))

    def list_toppings(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM toppings ORDER BY sort_order, id").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["is_available"] = bool(d["is_available"])
                out.append(d)
            return out

    def save_topping(self, payload: dict[str, Any], topping_id: int | None = None) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()
        if not name:
            raise ValueError("Tên topping không được để trống.")
        price = int(payload.get("price") or 0)
        is_available = 1 if payload.get("is_available", True) else 0
        sort_order = int(payload.get("sort_order", 0) or 0)
        with self.connect() as conn:
            if topping_id is None:
                topping_id = self._insert_and_get_id(
                    conn,
                    "INSERT INTO toppings (name, price, is_available, sort_order) VALUES (?, ?, ?, ?)",
                    (name, price, is_available, sort_order),
                )
            else:
                conn.execute(
                    "UPDATE toppings SET name=?, price=?, is_available=?, sort_order=? WHERE id=?",
                    (name, price, is_available, sort_order, topping_id),
                )
            row = conn.execute("SELECT * FROM toppings WHERE id=?", (topping_id,)).fetchone()
            d = dict(row)
            d["is_available"] = bool(d["is_available"])
            return d

    def delete_topping(self, topping_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM toppings WHERE id=?", (topping_id,))

    # ---------------- Bàn & Phiên phục vụ ----------------

    def list_tables_overview(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            tables = conn.execute(
                "SELECT * FROM tables WHERE is_active = 1 ORDER BY sort_order, id"
            ).fetchall()
            result: list[dict[str, Any]] = []
            for t in tables:
                d = dict(t)
                d["session"] = None
                d["open_requests_count"] = 0
                d["pending_items_count"] = 0
                if d["current_session_id"]:
                    sess = conn.execute(
                        "SELECT * FROM table_sessions WHERE id=? AND status='open'",
                        (d["current_session_id"],),
                    ).fetchone()
                    if sess:
                        d["session"] = dict(sess)
                        d["pending_items_count"] = conn.execute(
                            """
                            SELECT COALESCE(SUM(oi.quantity), 0) AS c
                            FROM order_items oi
                            JOIN orders o ON o.id = oi.order_id
                            WHERE o.session_id = ? AND oi.status IN ('pending', 'preparing')
                            """,
                            (sess["id"],),
                        ).fetchone()["c"]
                d["open_requests_count"] = conn.execute(
                    "SELECT COUNT(*) AS c FROM service_requests WHERE table_id=? AND status='open'",
                    (d["id"],),
                ).fetchone()["c"]
                result.append(d)
            return result

    def save_table(self, payload: dict[str, Any], table_id: int | None = None) -> dict[str, Any]:
        name = str(payload.get("name", "")).strip()
        if not name:
            raise ValueError("Tên bàn không được để trống.")
        area = str(payload.get("area", "Tầng 1")).strip() or "Tầng 1"
        sort_order = int(payload.get("sort_order", 0) or 0)
        raw_code = str(payload.get("code", "")).strip()
        code = slugify_table_code(raw_code or name)

        with self.connect() as conn:
            if table_id is None:
                existing = conn.execute("SELECT id FROM tables WHERE code=?", (code,)).fetchone()
                if existing:
                    code = f"{code}-{secrets.token_hex(2)}"
                table_id = self._insert_and_get_id(
                    conn,
                    "INSERT INTO tables (code, name, area, sort_order) VALUES (?, ?, ?, ?)",
                    (code, name, area, sort_order),
                )
            else:
                dup = conn.execute("SELECT id FROM tables WHERE code=? AND id<>?", (code, table_id)).fetchone()
                if dup:
                    raise ValueError("Mã định danh bàn này đã được sử dụng cho bàn khác.")
                conn.execute(
                    "UPDATE tables SET code=?, name=?, area=?, sort_order=? WHERE id=?",
                    (code, name, area, sort_order, table_id),
                )
            row = conn.execute("SELECT * FROM tables WHERE id=?", (table_id,)).fetchone()
            return dict(row)

    def delete_table(self, table_id: int) -> None:
        with self.connect() as conn:
            row = conn.execute("SELECT current_session_id FROM tables WHERE id=?", (table_id,)).fetchone()
            if row and row["current_session_id"]:
                raise ValueError("Bàn đang có khách phục vụ, hãy thanh toán hoặc chuyển bàn trước khi xóa.")
            conn.execute("UPDATE tables SET is_active=0 WHERE id=?", (table_id,))

    def get_table_by_code(self, code: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM tables WHERE code=? AND is_active=1", (code,)).fetchone()
            return dict(row) if row else None

    def get_table_session_detail(self, table_id: int) -> dict[str, Any]:
        with self.connect() as conn:
            table_row = conn.execute("SELECT * FROM tables WHERE id=? AND is_active=1", (table_id,)).fetchone()
            if not table_row:
                raise ValueError("Không tìm thấy bàn.")
            table = dict(table_row)
            session_data = None
            orders_data: list[dict[str, Any]] = []
            requests_data: list[dict[str, Any]] = []

            if table["current_session_id"]:
                sess = conn.execute(
                    "SELECT * FROM table_sessions WHERE id=? AND status='open'",
                    (table["current_session_id"],),
                ).fetchone()
                if sess:
                    session_data = dict(sess)
                    orders_data = self._load_session_orders(conn, sess["id"])

            req_rows = conn.execute(
                "SELECT * FROM service_requests WHERE table_id=? AND status='open' ORDER BY id DESC",
                (table_id,),
            ).fetchall()
            requests_data = [dict(r) for r in req_rows]

            return {
                "table": table,
                "session": session_data,
                "orders": orders_data,
                "requests": requests_data,
            }

    def _load_session_orders(self, conn: Any, session_id: int) -> list[dict[str, Any]]:
        orders = conn.execute(
            "SELECT * FROM orders WHERE session_id=? ORDER BY id ASC",
            (session_id,),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for o in orders:
            od = dict(o)
            items = conn.execute("SELECT * FROM order_items WHERE order_id=? ORDER BY id ASC", (o["id"],)).fetchall()
            od["items"] = []
            for it in items:
                itd = dict(it)
                itd["toppings"] = safe_json_loads(itd.pop("toppings_json", "[]"), [])
                od["items"].append(itd)
            out.append(od)
        return out

    def _recalculate_session_totals(self, conn: Any, session_id: int) -> dict[str, Any]:
        orders = conn.execute("SELECT id FROM orders WHERE session_id=?", (session_id,)).fetchall()
        subtotal = 0
        for o in orders:
            order_sum = conn.execute(
                "SELECT COALESCE(SUM(line_total), 0) AS s FROM order_items WHERE order_id=? AND status<>'cancelled'",
                (o["id"],),
            ).fetchone()["s"]
            conn.execute("UPDATE orders SET total_amount=? WHERE id=?", (int(order_sum), o["id"]))
            subtotal += int(order_sum)

        sess = conn.execute("SELECT * FROM table_sessions WHERE id=?", (session_id,)).fetchone()
        d_type = sess["discount_type"]
        d_val = int(sess["discount_value"] or 0)
        discount_amount = 0
        if d_type == "percent":
            discount_amount = int(round(subtotal * min(max(d_val, 0), 100) / 100))
        elif d_type == "amount":
            discount_amount = min(max(d_val, 0), subtotal)
        total_amount = max(0, subtotal - discount_amount)

        conn.execute(
            "UPDATE table_sessions SET subtotal=?, total_amount=? WHERE id=?",
            (subtotal, total_amount, session_id),
        )
        updated = conn.execute("SELECT * FROM table_sessions WHERE id=?", (session_id,)).fetchone()
        return dict(updated)

    def _ensure_open_session(self, conn: Any, table_id: int) -> int:
        table = conn.execute("SELECT * FROM tables WHERE id=? AND is_active=1", (table_id,)).fetchone()
        if not table:
            raise ValueError("Bàn không tồn tại hoặc đã ngừng sử dụng.")
        if table["current_session_id"]:
            sess = conn.execute(
                "SELECT id FROM table_sessions WHERE id=? AND status='open'",
                (table["current_session_id"],),
            ).fetchone()
            if sess:
                return int(sess["id"])

        sess_id = self._insert_and_get_id(
            conn,
            """
            INSERT INTO table_sessions (session_token, table_id, status, opened_at)
            VALUES (?, ?, 'open', ?)
            """,
            (secrets.token_urlsafe(12), table_id, now_iso()),
        )
        conn.execute(
            "UPDATE tables SET status='occupied', current_session_id=? WHERE id=?",
            (sess_id, table_id),
        )
        return sess_id

    # ---------------- Đặt món & Xử lý đơn ----------------

    def create_order(
        self,
        table_code_or_id: str | int,
        items_payload: list[dict[str, Any]],
        order_note: str = "",
        source: str = "customer",
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if not items_payload:
            raise ValueError("Giỏ hàng đang trống, vui lòng chọn ít nhất 1 món.")

        with self.connect() as conn:
            if isinstance(table_code_or_id, int) or str(table_code_or_id).isdigit():
                table = conn.execute(
                    "SELECT * FROM tables WHERE (id=? OR code=?) AND is_active=1",
                    (int(table_code_or_id), str(table_code_or_id)),
                ).fetchone()
            else:
                table = conn.execute(
                    "SELECT * FROM tables WHERE code=? AND is_active=1",
                    (str(table_code_or_id).strip(),),
                ).fetchone()
            if not table:
                raise ValueError("Mã bàn không hợp lệ hoặc đã ngừng hoạt động.")

            auto_accept_row = conn.execute("SELECT value FROM settings WHERE key='auto_accept_order'").fetchone()
            auto_accept = auto_accept_row and auto_accept_row["value"] == "1"
            initial_status = "preparing" if (auto_accept or source == "staff") else "pending"

            session_id = self._ensure_open_session(conn, table["id"])
            now = now_iso()

            validated_items: list[dict[str, Any]] = []
            for req_item in items_payload:
                menu_id = int(req_item.get("menu_item_id") or 0)
                qty = int(req_item.get("quantity") or 0)
                if qty <= 0 or qty > 99:
                    raise ValueError("Số lượng món không hợp lệ.")

                menu_row = conn.execute(
                    "SELECT * FROM menu_items WHERE id=?",
                    (menu_id,),
                ).fetchone()
                if not menu_row:
                    raise ValueError("Có món không còn tồn tại trong thực đơn.")
                if source == "customer" and not menu_row["is_available"]:
                    raise ValueError(f"Món '{menu_row['name']}' hiện đã hết hàng.")

                unit_price = int(menu_row["price"])
                size_name = str(req_item.get("size_name", "")).strip()
                if menu_row["has_size"]:
                    sizes = safe_json_loads(menu_row["sizes_json"], [])
                    matched_size = next((s for s in sizes if s["name"] == size_name), None)
                    if matched_size:
                        unit_price += int(matched_size.get("price_delta", 0))
                    elif sizes:
                        size_name = sizes[0]["name"]
                        unit_price += int(sizes[0].get("price_delta", 0))
                else:
                    size_name = ""

                topping_ids = [int(tid) for tid in (req_item.get("topping_ids") or []) if str(tid).isdigit()]
                chosen_toppings: list[dict[str, Any]] = []
                if menu_row["allow_toppings"] and topping_ids:
                    placeholders = ",".join("?" for _ in topping_ids)
                    t_rows = conn.execute(
                        f"SELECT id, name, price, is_available FROM toppings WHERE id IN ({placeholders})",
                        topping_ids,
                    ).fetchall()
                    for tr in t_rows:
                        if source == "customer" and not tr["is_available"]:
                            continue
                        unit_price += int(tr["price"])
                        chosen_toppings.append({"id": tr["id"], "name": tr["name"], "price": int(tr["price"])})

                unit_price = max(0, unit_price)
                line_total = unit_price * qty
                sugar = str(req_item.get("sugar_level", "")).strip() if menu_row["has_ice_sugar"] else ""
                ice = str(req_item.get("ice_level", "")).strip() if menu_row["has_ice_sugar"] else ""
                note = str(req_item.get("note", "")).strip()[:120]

                validated_items.append(
                    {
                        "menu_item_id": menu_row["id"],
                        "item_name": menu_row["name"],
                        "unit_price": unit_price,
                        "quantity": qty,
                        "size_name": size_name,
                        "sugar_level": sugar,
                        "ice_level": ice,
                        "toppings": chosen_toppings,
                        "note": note,
                        "line_total": line_total,
                    }
                )

            order_total = sum(x["line_total"] for x in validated_items)
            order_id = self._insert_and_get_id(
                conn,
                """
                INSERT INTO orders (session_id, table_id, order_code, source, status, note, total_amount, created_at, updated_at)
                VALUES (?, ?, '', ?, ?, ?, ?, ?, ?)
                """,
                (session_id, table["id"], source, initial_status, order_note.strip()[:200], order_total, now, now),
            )
            order_code = f"#{order_id:04d}"
            conn.execute("UPDATE orders SET order_code=? WHERE id=?", (order_code, order_id))

            for vi in validated_items:
                conn.execute(
                    """
                    INSERT INTO order_items
                    (order_id, menu_item_id, item_name, unit_price, quantity, size_name, sugar_level, ice_level, toppings_json, note, line_total, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        order_id,
                        vi["menu_item_id"],
                        vi["item_name"],
                        vi["unit_price"],
                        vi["quantity"],
                        vi["size_name"],
                        vi["sugar_level"],
                        vi["ice_level"],
                        json.dumps(vi["toppings"], ensure_ascii=False),
                        vi["note"],
                        vi["line_total"],
                        initial_status,
                    ),
                )

            session_updated = self._recalculate_session_totals(conn, session_id)
            order_payload = {
                "id": order_id,
                "order_code": order_code,
                "session_id": session_id,
                "table_id": table["id"],
                "table_code": table["code"],
                "table_name": table["name"],
                "source": source,
                "status": initial_status,
                "note": order_note.strip()[:200],
                "total_amount": order_total,
                "created_at": now,
                "items": validated_items,
            }
            return order_payload, session_updated

    def update_order_status(self, order_id: int, new_status: str) -> dict[str, Any]:
        if new_status not in ("pending", "preparing", "served", "cancelled"):
            raise ValueError("Trạng thái đơn không hợp lệ.")
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if not row:
                raise ValueError("Không tìm thấy đơn hàng.")
            conn.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?", (new_status, now_iso(), order_id))
            conn.execute(
                "UPDATE order_items SET status=? WHERE order_id=? AND status<>'cancelled'",
                (new_status, order_id),
            )
            if new_status == "cancelled":
                conn.execute("UPDATE order_items SET status='cancelled' WHERE order_id=?", (order_id,))
            session = self._recalculate_session_totals(conn, row["session_id"])
            return {"order_id": order_id, "table_id": row["table_id"], "status": new_status, "session": session}

    def update_order_item_status(self, item_id: int, new_status: str) -> dict[str, Any]:
        if new_status not in ("pending", "preparing", "served", "cancelled"):
            raise ValueError("Trạng thái món không hợp lệ.")
        with self.connect() as conn:
            item = conn.execute(
                """
                SELECT oi.*, o.session_id, o.table_id
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                WHERE oi.id=?
                """,
                (item_id,),
            ).fetchone()
            if not item:
                raise ValueError("Không tìm thấy món trong đơn.")

            conn.execute("UPDATE order_items SET status=? WHERE id=?", (new_status, item_id))
            siblings = conn.execute("SELECT status FROM order_items WHERE order_id=?", (item["order_id"],)).fetchall()
            statuses = [s["status"] for s in siblings]
            active_statuses = [st for st in statuses if st != "cancelled"]
            if not active_statuses:
                order_status = "cancelled"
            elif all(st == "served" for st in active_statuses):
                order_status = "served"
            elif any(st == "preparing" for st in active_statuses):
                order_status = "preparing"
            elif any(st == "pending" for st in active_statuses):
                order_status = "pending"
            else:
                order_status = "served"
            conn.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?", (order_status, now_iso(), item["order_id"]))
            session = self._recalculate_session_totals(conn, item["session_id"])
            return {
                "item_id": item_id,
                "order_id": item["order_id"],
                "table_id": item["table_id"],
                "order_status": order_status,
                "session": session,
            }

    def list_barista_queue(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT oi.*, o.order_code, o.created_at, o.note AS order_note, t.id AS table_id, t.name AS table_name
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                JOIN table_sessions ts ON ts.id = o.session_id
                JOIN tables t ON t.id = o.table_id
                WHERE ts.status = 'open' AND oi.status IN ('pending', 'preparing')
                ORDER BY oi.id ASC
                """
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["toppings"] = safe_json_loads(d.pop("toppings_json", "[]"), [])
                out.append(d)
            return out

    # ---------------- Yêu cầu phục vụ & Thanh toán ----------------

    def create_service_request(
        self,
        table_code: str,
        request_type: str,
        message: str = "",
        payment_method: str = "",
    ) -> dict[str, Any]:
        if request_type not in ("call_staff", "request_bill", "other"):
            raise ValueError("Loại yêu cầu không hợp lệ.")
        with self.connect() as conn:
            table = conn.execute("SELECT * FROM tables WHERE code=? AND is_active=1", (table_code,)).fetchone()
            if not table:
                raise ValueError("Không tìm thấy bàn.")
            session_id = table["current_session_id"]
            session_total = 0
            if session_id:
                sess = conn.execute("SELECT total_amount FROM table_sessions WHERE id=?", (session_id,)).fetchone()
                if sess:
                    session_total = int(sess["total_amount"])

            if request_type == "request_bill" and table["status"] == "occupied":
                conn.execute("UPDATE tables SET status='paying' WHERE id=?", (table["id"],))

            now = now_iso()
            req_id = self._insert_and_get_id(
                conn,
                """
                INSERT INTO service_requests (table_id, session_id, request_type, message, payment_method, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'open', ?)
                """,
                (table["id"], session_id, request_type, message.strip()[:200], payment_method.strip(), now),
            )
            return {
                "id": req_id,
                "table_id": table["id"],
                "table_code": table["code"],
                "table_name": table["name"],
                "session_id": session_id,
                "session_total": session_total,
                "request_type": request_type,
                "message": message.strip()[:200],
                "payment_method": payment_method.strip(),
                "created_at": now,
            }

    def list_open_requests(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT sr.*, t.name AS table_name, t.code AS table_code,
                       COALESCE(ts.total_amount, 0) AS session_total
                FROM service_requests sr
                JOIN tables t ON t.id = sr.table_id
                LEFT JOIN table_sessions ts ON ts.id = sr.session_id
                WHERE sr.status = 'open'
                ORDER BY sr.id DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def resolve_service_request(self, request_id: int) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM service_requests WHERE id=?", (request_id,)).fetchone()
            if not row:
                raise ValueError("Không tìm thấy yêu cầu.")
            conn.execute(
                "UPDATE service_requests SET status='resolved', resolved_at=? WHERE id=?",
                (now_iso(), request_id),
            )
            return dict(row)

    def apply_discount(self, table_id: int, discount_type: str, discount_value: int) -> dict[str, Any]:
        if discount_type not in ("none", "percent", "amount"):
            raise ValueError("Loại giảm giá không hợp lệ.")
        with self.connect() as conn:
            table = conn.execute("SELECT * FROM tables WHERE id=?", (table_id,)).fetchone()
            if not table or not table["current_session_id"]:
                raise ValueError("Bàn hiện không có hóa đơn đang mở.")
            conn.execute(
                "UPDATE table_sessions SET discount_type=?, discount_value=? WHERE id=?",
                (discount_type, max(0, int(discount_value or 0)), table["current_session_id"]),
            )
            return self._recalculate_session_totals(conn, table["current_session_id"])

    def checkout_table(self, table_id: int, payment_method: str, note: str = "") -> dict[str, Any]:
        if payment_method not in ("cash", "transfer"):
            raise ValueError("Hình thức thanh toán không hợp lệ (cash/transfer).")
        with self.connect() as conn:
            table = conn.execute("SELECT * FROM tables WHERE id=? AND is_active=1", (table_id,)).fetchone()
            if not table or not table["current_session_id"]:
                raise ValueError("Bàn không có hóa đơn đang phục vụ để thanh toán.")
            sess_id = int(table["current_session_id"])
            sess = self._recalculate_session_totals(conn, sess_id)

            now = now_iso()
            conn.execute(
                """
                UPDATE table_sessions
                SET status='paid', payment_method=?, note=?, closed_at=?
                WHERE id=?
                """,
                (payment_method, note.strip()[:250], now, sess_id),
            )
            conn.execute(
                """
                UPDATE order_items SET status='served'
                WHERE status IN ('pending', 'preparing')
                  AND order_id IN (SELECT id FROM orders WHERE session_id=?)
                """,
                (sess_id,),
            )
            conn.execute(
                "UPDATE orders SET status='served', updated_at=? WHERE session_id=? AND status IN ('pending', 'preparing')",
                (now, sess_id),
            )
            conn.execute(
                "UPDATE service_requests SET status='resolved', resolved_at=? WHERE table_id=? AND status='open'",
                (now, table_id),
            )
            conn.execute(
                "UPDATE tables SET status='empty', current_session_id=NULL WHERE id=?",
                (table_id,),
            )
            sess["status"] = "paid"
            sess["payment_method"] = payment_method
            sess["closed_at"] = now
            sess["table_name"] = table["name"]
            return sess

    def move_or_merge_table(self, source_table_id: int, target_table_id: int) -> dict[str, Any]:
        if source_table_id == target_table_id:
            raise ValueError("Vui lòng chọn một bàn khác để chuyển hoặc gộp.")
        with self.connect() as conn:
            src = conn.execute("SELECT * FROM tables WHERE id=? AND is_active=1", (source_table_id,)).fetchone()
            dst = conn.execute("SELECT * FROM tables WHERE id=? AND is_active=1", (target_table_id,)).fetchone()
            if not src or not dst:
                raise ValueError("Không tìm thấy bàn nguồn hoặc bàn đích.")
            if not src["current_session_id"]:
                raise ValueError("Bàn nguồn đang trống.")

            src_sess_id = int(src["current_session_id"])
            if not dst["current_session_id"]:
                conn.execute("UPDATE table_sessions SET table_id=? WHERE id=?", (target_table_id, src_sess_id))
                conn.execute("UPDATE orders SET table_id=? WHERE session_id=?", (target_table_id, src_sess_id))
                conn.execute(
                    "UPDATE service_requests SET table_id=? WHERE session_id=? AND status='open'",
                    (target_table_id, src_sess_id),
                )
                conn.execute(
                    "UPDATE tables SET status=?, current_session_id=? WHERE id=?",
                    (src["status"], src_sess_id, target_table_id),
                )
                conn.execute("UPDATE tables SET status='empty', current_session_id=NULL WHERE id=?", (source_table_id,))
                return {"action": "moved", "source_id": source_table_id, "target_id": target_table_id}

            dst_sess_id = int(dst["current_session_id"])
            conn.execute("UPDATE orders SET session_id=?, table_id=? WHERE session_id=?", (dst_sess_id, target_table_id, src_sess_id))
            conn.execute(
                "UPDATE service_requests SET session_id=?, table_id=? WHERE session_id=? AND status='open'",
                (dst_sess_id, target_table_id, src_sess_id),
            )
            conn.execute(
                "UPDATE table_sessions SET status='cancelled', subtotal=0, total_amount=0, note=?, closed_at=? WHERE id=?",
                (f"Đã gộp vào {dst['name']}", now_iso(), src_sess_id),
            )
            conn.execute("UPDATE tables SET status='empty', current_session_id=NULL WHERE id=?", (source_table_id,))
            self._recalculate_session_totals(conn, dst_sess_id)
            return {"action": "merged", "source_id": source_table_id, "target_id": target_table_id}

    def close_empty_session(self, table_id: int) -> None:
        """Hủy phiên bàn đang mở khi không còn món hoạt động hoặc khách rời đi chưa gọi món."""
        with self.connect() as conn:
            table = conn.execute("SELECT * FROM tables WHERE id=?", (table_id,)).fetchone()
            if not table or not table["current_session_id"]:
                return
            sess_id = int(table["current_session_id"])
            now = now_iso()
            conn.execute(
                "UPDATE table_sessions SET status='cancelled', closed_at=? WHERE id=?",
                (now, sess_id),
            )
            conn.execute(
                "UPDATE service_requests SET status='resolved', resolved_at=? WHERE table_id=? AND status='open'",
                (now, table_id),
            )
            conn.execute("UPDATE tables SET status='empty', current_session_id=NULL WHERE id=?", (table_id,))

    # ---------------- Thống kê doanh thu & Lịch sử hóa đơn ----------------

    def get_reports(self, start_date: str | None = None, end_date: str | None = None) -> dict[str, Any]:
        s_date = (start_date or today_date()).strip()
        e_date = (end_date or today_date()).strip()
        s_ts = f"{s_date} 00:00:00"
        e_ts = f"{e_date} 23:59:59"

        with self.connect() as conn:
            summary = conn.execute(
                """
                SELECT
                    COUNT(*) AS bill_count,
                    COALESCE(SUM(total_amount), 0) AS revenue,
                    COALESCE(SUM(CASE WHEN payment_method='cash' THEN total_amount ELSE 0 END), 0) AS cash_revenue,
                    COALESCE(SUM(CASE WHEN payment_method='transfer' THEN total_amount ELSE 0 END), 0) AS transfer_revenue,
                    COALESCE(SUM(subtotal - total_amount), 0) AS total_discount
                FROM table_sessions
                WHERE status='paid' AND closed_at BETWEEN ? AND ?
                """,
                (s_ts, e_ts),
            ).fetchone()

            top_items = conn.execute(
                """
                SELECT oi.item_name, SUM(oi.quantity) AS qty, SUM(oi.line_total) AS revenue
                FROM order_items oi
                JOIN orders o ON o.id = oi.order_id
                JOIN table_sessions ts ON ts.id = o.session_id
                WHERE ts.status='paid' AND oi.status<>'cancelled' AND ts.closed_at BETWEEN ? AND ?
                GROUP BY oi.item_name
                ORDER BY qty DESC, revenue DESC
                LIMIT 10
                """,
                (s_ts, e_ts),
            ).fetchall()

            daily = conn.execute(
                """
                SELECT substr(closed_at, 1, 10) AS day, COUNT(*) AS bills, COALESCE(SUM(total_amount), 0) AS revenue
                FROM table_sessions
                WHERE status='paid' AND closed_at BETWEEN ? AND ?
                GROUP BY substr(closed_at, 1, 10)
                ORDER BY day ASC
                """,
                (s_ts, e_ts),
            ).fetchall()

            bills = conn.execute(
                """
                SELECT ts.*, t.name AS table_name
                FROM table_sessions ts
                JOIN tables t ON t.id = ts.table_id
                WHERE ts.status='paid' AND ts.closed_at BETWEEN ? AND ?
                ORDER BY ts.closed_at DESC, ts.id DESC
                LIMIT 200
                """,
                (s_ts, e_ts),
            ).fetchall()

            bill_list: list[dict[str, Any]] = []
            for b in bills:
                bd = dict(b)
                bd["orders"] = self._load_session_orders(conn, b["id"])
                bill_list.append(bd)

        bill_count = int(summary["bill_count"])
        revenue = int(summary["revenue"])
        return {
            "start_date": s_date,
            "end_date": e_date,
            "summary": {
                "bill_count": bill_count,
                "revenue": revenue,
                "avg_bill": int(round(revenue / bill_count)) if bill_count else 0,
                "cash_revenue": int(summary["cash_revenue"]),
                "transfer_revenue": int(summary["transfer_revenue"]),
                "total_discount": int(summary["total_discount"]),
            },
            "top_items": [dict(r) for r in top_items],
            "daily_revenue": [dict(r) for r in daily],
            "bills": bill_list,
        }

    def export_reports_csv(self, start_date: str | None = None, end_date: str | None = None) -> str:
        report = self.get_reports(start_date, end_date)
        buf = io.StringIO()
        buf.write("\ufeff")
        writer = csv.writer(buf)
        writer.writerow(["Mã hóa đơn", "Bàn", "Giờ vào", "Giờ thanh toán", "Hình thức", "Tạm tính", "Giảm giá", "Thành tiền", "Chi tiết món"])
        for b in report["bills"]:
            items_summary = "; ".join(
                f"{it['quantity']}x {it['item_name']}" + (f" ({it['size_name']})" if it["size_name"] else "")
                for o in b["orders"]
                for it in o["items"]
                if it["status"] != "cancelled"
            )
            method = "Chuyển khoản" if b["payment_method"] == "transfer" else "Tiền mặt"
            writer.writerow([
                f"HD-{b['id']:04d}",
                b["table_name"],
                b["opened_at"],
                b["closed_at"] or "",
                method,
                b["subtotal"],
                max(0, b["subtotal"] - b["total_amount"]),
                b["total_amount"],
                items_summary,
            ])
        return buf.getvalue()
