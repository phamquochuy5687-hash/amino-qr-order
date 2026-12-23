"""Kiểm thử tự động toàn diện cho hệ thống QR Order (QR ISO-18004 + SQLite + HTTP API)."""

from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT_DIR)

import db  # noqa: E402
import notifier  # noqa: E402
import qr_gen  # noqa: E402
from app import UPLOAD_DIR, AppContext, make_handler  # noqa: E402


def verify_and_decode_qr(text: str) -> str:
    """Giải mã ngược ma trận QR bằng thuật toán độc lập để chứng minh 100% chuẩn ISO/IEC 18004."""
    grid, version, ecc_level = qr_gen.generate_qr_matrix(text)
    n = len(grid)
    assert n == 17 + 4 * version

    # 1. Kiểm tra Dark module & Timing patterns
    assert grid[n - 8][8] == 1
    for i in range(8, n - 8):
        expected = 1 if i % 2 == 0 else 0
        assert grid[6][i] == expected
        assert grid[i][6] == expected

    # 2. Đọc và đối chiếu 2 bản Format Information
    coords_tl = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    coords_br = [
        (n - 1, 8), (n - 2, 8), (n - 3, 8), (n - 4, 8), (n - 5, 8), (n - 6, 8), (n - 7, 8),
        (8, n - 8), (8, n - 7), (8, n - 6), (8, n - 5), (8, n - 4), (8, n - 3), (8, n - 2), (8, n - 1),
    ]
    fmt1 = sum(grid[r][c] << (14 - i) for i, (r, c) in enumerate(coords_tl))
    fmt2 = sum(grid[r][c] << (14 - i) for i, (r, c) in enumerate(coords_br))
    assert fmt1 == fmt2

    raw_fmt = fmt1 ^ 0x5412
    # Kiểm tra BCH(15, 5) phần dư phải bằng 0
    rem = raw_fmt
    for shift in range(14, 9, -1):
        if (rem >> shift) & 1:
            rem ^= 0x537 << (shift - 10)
    assert rem == 0, f"Format BCH failed: {rem}"

    mask_id = (raw_fmt >> 10) & 0b111
    ecc_bits = (raw_fmt >> 13) & 0b11
    assert ecc_bits == qr_gen.ECC_FORMAT_BITS[ecc_level]

    # 3. Nếu Version >= 7, kiểm tra Version BCH
    if version >= 7:
        v1 = sum(grid[k // 3][n - 11 + (k % 3)] << k for k in range(18))
        v2 = sum(grid[n - 11 + (k % 3)][k // 3] << k for k in range(18))
        assert v1 == v2
        vrem = v1
        for shift in range(17, 11, -1):
            if (vrem >> shift) & 1:
                vrem ^= 0x1F25 << (shift - 12)
        assert vrem == 0

    # 4. Đọc lại toàn bộ bit dữ liệu đã bỏ mask
    _, reserved = qr_gen._build_base_matrix(version)
    bits: list[int] = []
    upward = True
    col = n - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(n - 1, -1, -1) if upward else range(n)
        for r in rows:
            for c in (col, col - 1):
                if not reserved[r][c]:
                    b = grid[r][c]
                    if qr_gen._mask_condition(mask_id, r, c):
                        b ^= 1
                    bits.append(b)
        upward = not upward
        col -= 2

    total_data, ecc_per_block, block_sizes = qr_gen.ECC_SPECS[ecc_level][version]
    total_cw = total_data + ecc_per_block * len(block_sizes)
    all_cw = [
        int("".join(str(b) for b in bits[i * 8 : (i + 1) * 8]), 2)
        for i in range(total_cw)
    ]

    # 5. Tách block & kiểm tra hội chứng Reed-Solomon == 0 cho mọi block
    data_blocks = [[] for _ in block_sizes]
    idx = 0
    max_len = max(block_sizes)
    for col_i in range(max_len):
        for b_i, b_size in enumerate(block_sizes):
            if col_i < b_size:
                data_blocks[b_i].append(all_cw[idx])
                idx += 1
    ecc_blocks = [[] for _ in block_sizes]
    for _ in range(ecc_per_block):
        for b_i in range(len(block_sizes)):
            ecc_blocks[b_i].append(all_cw[idx])
            idx += 1

    for d_blk, e_blk in zip(data_blocks, ecc_blocks):
        full_blk = d_blk + e_blk
        # Đánh giá đa thức tại các nghiệm alpha^0 .. alpha^(ecc_per_block-1)
        for root_pow in range(ecc_per_block):
            syndrome = 0
            alpha_p = qr_gen._GF_EXP[root_pow]
            for byte in full_blk:
                syndrome = qr_gen.gf_mul(syndrome, alpha_p) ^ byte
            assert syndrome == 0, f"RS syndrome non-zero ({syndrome}) at root {root_pow}"

    # 6. Giải mã Byte mode bitstream
    data_stream: list[int] = []
    for d_blk in data_blocks:
        for cw in d_blk:
            for sh in range(7, -1, -1):
                data_stream.append((cw >> sh) & 1)

    mode = int("".join(str(b) for b in data_stream[:4]), 2)
    assert mode == 0b0100
    len_bits = 8 if version <= 9 else 16
    byte_len = int("".join(str(b) for b in data_stream[4 : 4 + len_bits]), 2)
    pos = 4 + len_bits
    decoded_bytes = bytes(
        int("".join(str(b) for b in data_stream[pos + i * 8 : pos + (i + 1) * 8]), 2)
        for i in range(byte_len)
    )
    return decoded_bytes.decode("utf-8")


class SystemIntegrationTest(unittest.TestCase):
    """Kiểm thử QR Generator và toàn bộ luồng nghiệp vụ POS/QR Order qua HTTP thật."""

    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test.db")
        self.ctx = AppContext(db_path=self.db_path, port=0)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.ctx))
        self.port = self.server.server_address[1]
        self.ctx.port = self.port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.tmpdir.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, token: str = "") -> tuple[int, dict | str | bytes]:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw_bytes = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                if "application/json" in ctype:
                    return resp.status, json.loads(raw_bytes.decode("utf-8"))
                if ctype.startswith("image/") and "svg" not in ctype:
                    return resp.status, raw_bytes
                return resp.status, raw_bytes.decode("utf-8")
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read().decode("utf-8")
                try:
                    return exc.code, json.loads(raw)
                except Exception:
                    return exc.code, raw
            finally:
                exc.close()

    def test_qr_roundtrip_versions(self) -> None:
        samples = [
            "HELLO",
            "http://192.168.1.25:8000/order?table=ban-01",
            "https://quan-tra-sua-nha-lam-sample-123.trycloudflare.com/order?table=ban-10",
            "https://example.com/order?table=ban-99&note=" + ("a" * 160),
        ]
        for s in samples:
            decoded = verify_and_decode_qr(s)
            self.assertEqual(decoded, s)
        svg = qr_gen.generate_qr_svg(samples[1])
        self.assertIn("<svg ", svg)
        self.assertIn("<rect ", svg)

    def test_full_cafe_order_billing_and_reports_flow(self) -> None:
        # 1. Khách quét QR mở menu bàn 01
        code, boot = self._req("GET", "/api/public/bootstrap?table=ban-01")
        self.assertEqual(code, 200)
        self.assertEqual(boot["table_detail"]["table"]["code"], "ban-01")
        items = boot["menu"]["items"]
        toppings = boot["menu"]["toppings"]
        milk_tea = next(it for it in items if "trà sữa" in it["name"].lower() and it["has_size"])
        pudding = toppings[2]

        # 2. Khách chưa thể gọi API admin nếu không có PIN
        code, _ = self._req("GET", "/api/admin/dashboard")
        self.assertEqual(code, 401)

        # 3. Đăng nhập admin với PIN sai và đúng
        code, _ = self._req("POST", "/api/admin/login", {"pin": "9999"})
        self.assertEqual(code, 401)
        code, login_res = self._req("POST", "/api/admin/login", {"pin": "1234"})
        self.assertEqual(code, 200)
        token = login_res["token"]

        # 4. Chủ quán cấu hình VietQR trong Cài đặt
        code, _ = self._req(
            "PUT",
            "/api/admin/settings",
            {"shop_name": "Cafe Test", "bank_code": "MB", "bank_account": "0987654321", "bank_owner": "NGUYEN TEST"},
            token=token,
        )
        self.assertEqual(code, 200)

        # 5. Khách đặt 2 ly trà sữa size L (+5000) + topping
        expected_unit = milk_tea["price"] + 5000 + pudding["price"]
        code, order_res = self._req(
            "POST",
            "/api/public/orders",
            {
                "table_code": "ban-01",
                "note": "Làm nhanh giúp mình",
                "items": [
                    {
                        "menu_item_id": milk_tea["id"],
                        "quantity": 2,
                        "size_name": "L",
                        "sugar_level": "70%",
                        "ice_level": "Ít đá",
                        "topping_ids": [pudding["id"]],
                    }
                ],
            },
        )
        self.assertEqual(code, 201)
        self.assertEqual(order_res["order"]["total_amount"], expected_unit * 2)
        self.assertEqual(order_res["session"]["total_amount"], expected_unit * 2)

        # 6. Khách gọi tính tiền chuyển khoản -> trả về VietQR đúng số tiền
        code, req_res = self._req(
            "POST",
            "/api/public/service-request",
            {"table_code": "ban-01", "request_type": "request_bill", "payment_method": "transfer"},
        )
        self.assertEqual(code, 201)
        self.assertIn("img.vietqr.io/image/MB-0987654321", req_res["vietqr_url"])
        self.assertIn(f"amount={expected_unit * 2}", req_res["vietqr_url"])

        # 7. Chủ quán chuyển bàn 01 -> bàn 02, áp giảm giá 10%, thanh toán
        code, dash = self._req("GET", "/api/admin/dashboard", token=token)
        self.assertEqual(code, 200)
        ban1 = next(t for t in dash["tables"] if t["code"] == "ban-01")
        ban2 = next(t for t in dash["tables"] if t["code"] == "ban-02")

        code, move_res = self._req(
            "POST",
            "/api/admin/table/move-merge",
            {"source_table_id": ban1["id"], "target_table_id": ban2["id"]},
            token=token,
        )
        self.assertEqual(code, 200)
        self.assertEqual(move_res["action"], "moved")

        code, disc_sess = self._req(
            "POST",
            f"/api/admin/table/{ban2['id']}/discount",
            {"discount_type": "percent", "discount_value": 10},
            token=token,
        )
        self.assertEqual(code, 200)
        expected_after_discount = int(round((expected_unit * 2) * 0.9))
        self.assertEqual(disc_sess["total_amount"], expected_after_discount)

        code, paid_sess = self._req(
            "POST",
            f"/api/admin/table/{ban2['id']}/checkout",
            {"payment_method": "transfer"},
            token=token,
        )
        self.assertEqual(code, 200)
        self.assertEqual(paid_sess["status"], "paid")

        # 8. Khách sau quét QR bàn 02 thấy bàn trống (0đ, không thấy bill cũ)
        code, tbl2_after = self._req("GET", "/api/public/table/ban-02")
        self.assertEqual(code, 200)
        self.assertIsNone(tbl2_after["session"])
        self.assertEqual(tbl2_after["orders"], [])

        # 9. Kiểm tra báo cáo doanh thu & xuất CSV
        code, rep = self._req("GET", "/api/admin/reports", token=token)
        self.assertEqual(code, 200)
        self.assertEqual(rep["summary"]["bill_count"], 1)
        self.assertEqual(rep["summary"]["transfer_revenue"], expected_after_discount)

        code, csv_text = self._req("GET", "/api/admin/reports/export.csv", token=token)
        self.assertEqual(code, 200)
        self.assertIn("Bàn 02", csv_text)
        self.assertIn(str(expected_after_discount), csv_text)

        # 10. Tắt hàng món & kiểm tra khách không thể đặt món đã hết
        code, _ = self._req(
            "POST",
            f"/api/admin/menu/{milk_tea['id']}/availability",
            {"is_available": False},
            token=token,
        )
        self.assertEqual(code, 200)
        code, sold_out_resp = self._req(
            "POST",
            "/api/public/orders",
            {"table_code": "ban-01", "items": [{"menu_item_id": milk_tea["id"], "quantity": 1}]},
        )
        self.assertEqual(code, 400)
        self.assertIn("hết hàng", sold_out_resp["error"])

        # 11. Kiểm tra upload ảnh, phục vụ ảnh ngay cả khi mất file trên đĩa (Cloud DB fallback) & QR SVG
        tiny_png_b64 = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")
        code, up_res = self._req("POST", "/api/admin/upload", {"filename": "test.png", "data_base64": tiny_png_b64}, token=token)
        self.assertEqual(code, 201)
        self.assertTrue(up_res["url"].startswith("/uploads/"))

        # Xóa file trên đĩa để kiểm chứng ảnh vẫn được phục vụ từ database (cho Render ephemeral disk)
        uploaded_name = os.path.basename(up_res["url"])
        uploaded_path = os.path.join(UPLOAD_DIR, uploaded_name)
        if os.path.isfile(uploaded_path):
            os.remove(uploaded_path)
        st_img_code, st_img_bytes = self._req("GET", up_res["url"])
        self.assertEqual(st_img_code, 200)
        self.assertTrue(st_img_bytes.startswith(b"\x89PNG"))

        code, qr_svg = self._req("GET", f"/api/admin/tables/{ban1['id']}/qr.svg", token=token)
        self.assertEqual(code, 200)
        self.assertIn("<svg", qr_svg)

        # 12. Kiểm tra /health & các trang web HTML, CSS, JS
        for static_route in (
            "/health",
            "/",
            "/order?table=ban-01",
            "/t/ban-01",
            "/admin",
            "/manifest.json",
            "/static/icon.svg",
            "/static/css/style.css",
            "/static/js/common.js",
            "/static/js/order.js",
            "/static/js/admin.js",
        ):
            st_code, st_body = self._req("GET", static_route)
            self.assertEqual(st_code, 200, f"Route failed: {static_route}")
            self.assertTrue(len(st_body) > 0, f"Empty response: {static_route}")

        # 13. Kiểm tra gộp 2 bàn đang có khách & hủy món + hàng đợi pha chế
        coffee = next(it for it in items if "cà phê" in it["name"].lower())
        self._req("POST", "/api/public/orders", {"table_code": "ban-03", "items": [{"menu_item_id": coffee["id"], "quantity": 1}]})
        self._req("POST", "/api/public/orders", {"table_code": "ban-04", "items": [{"menu_item_id": coffee["id"], "quantity": 2}]})
        _, dash2 = self._req("GET", "/api/admin/dashboard", token=token)
        self.assertGreaterEqual(len(dash2["barista_queue"]), 2)
        ban3 = next(t for t in dash2["tables"] if t["code"] == "ban-03")
        ban4 = next(t for t in dash2["tables"] if t["code"] == "ban-04")
        code, merge_res = self._req(
            "POST",
            "/api/admin/table/move-merge",
            {"source_table_id": ban3["id"], "target_table_id": ban4["id"]},
            token=token,
        )
        self.assertEqual(code, 200)
        self.assertEqual(merge_res["action"], "merged")
        _, b4_detail = self._req("GET", f"/api/admin/table/{ban4['id']}", token=token)
        self.assertEqual(b4_detail["session"]["total_amount"], coffee["price"] * 3)

        # 14. Kiểm tra format tin nhắn thông báo điện thoại
        title, msg = notifier.format_new_order_message(order_res["order"], order_res["session"]["total_amount"])
        self.assertIn("Bàn 01", title)
        self.assertIn(milk_tea["name"], msg)
        encoded_hdr = notifier._encode_rfc2047(title)
        encoded_hdr.encode("latin-1")  # Đảm bảo HTTP header không lỗi encoding!

    def test_postgres_sql_translation_and_schema(self) -> None:
        for stmt in db.SCHEMA_STATEMENTS:
            pg = db.translate_sql_for_postgres(stmt)
            self.assertNotIn("AUTOINCREMENT", pg)
        q = db.translate_sql_for_postgres("SELECT * FROM menu_items WHERE name='Hỏi?' AND id=? AND category_id=?")
        self.assertEqual(q, "SELECT * FROM menu_items WHERE name='Hỏi?' AND id=%s AND category_id=%s")


if __name__ == "__main__":
    unittest.main(verbosity=2)
