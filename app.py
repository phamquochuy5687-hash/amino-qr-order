"""Máy chủ web hệ thống QR Order tại bàn (0 đồng, không thư viện ngoài).

Chạy bằng: python app.py
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import queue
import re
import secrets
import threading
import urllib.parse
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from db import Database
from notifier import (
    dispatch_phone_notifications,
    format_new_order_message,
    format_service_request_message,
    send_test_notification,
)
from qr_gen import generate_qr_svg
from utils import (
    VIETNAM_BANKS,
    build_vietqr_url,
    create_admin_token,
    ensure_dir,
    get_lan_ip,
    verify_admin_token,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(BASE_DIR, "data"))
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")
DB_PATH = os.path.join(DATA_DIR, "quan_cafe.db")

ensure_dir(DATA_DIR)
ensure_dir(UPLOAD_DIR)


class EventBroker:
    """Bộ phát sự kiện real-time (Server-Sent Events) cho quầy thu ngân và bàn khách."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: dict[str, list[queue.Queue[str]]] = {}

    def subscribe(self, channel: str) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=64)
        with self._lock:
            self._subscribers.setdefault(channel, []).append(q)
        return q

    def unsubscribe(self, channel: str, q: queue.Queue[str]) -> None:
        with self._lock:
            subs = self._subscribers.get(channel)
            if subs and q in subs:
                subs.remove(q)
            if subs == []:
                self._subscribers.pop(channel, None)

    def publish(self, channel: str, event_name: str, payload: Any) -> None:
        msg = f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        with self._lock:
            targets = list(self._subscribers.get(channel, []))
        for q in targets:
            try:
                q.put_nowait(msg)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except queue.Empty:
                    pass


class AppContext:
    """Trạng thái dùng chung của ứng dụng."""

    def __init__(self, db_path: str = DB_PATH, port: int = 8000) -> None:
        self.db = Database(db_path)
        self.broker = EventBroker()
        self.port = port
        self.lan_ip = get_lan_ip()

    def build_vietqr_for_session(self, table_name: str, amount: int) -> str:
        if amount <= 0:
            return ""
        s = self.db.get_all_settings()
        return build_vietqr_url(
            bank_code=s.get("bank_code", ""),
            account_no=s.get("bank_account", ""),
            amount=amount,
            add_info=f"TT {table_name}",
            account_name=s.get("bank_owner", ""),
            template=s.get("vietqr_template", "compact2") or "compact2",
        )

    def get_base_url(self, request_host: str = "", forwarded_proto: str = "") -> str:
        s = self.db.get_all_settings()
        pub = s.get("public_base_url", "").strip().rstrip("/")
        if pub:
            return pub
        if request_host and not request_host.startswith(("127.0.0.1", "localhost")):
            if forwarded_proto in ("http", "https"):
                scheme = forwarded_proto
            else:
                scheme = "https" if (":443" in request_host or ("." in request_host and ":" not in request_host)) else "http"
            return f"{scheme}://{request_host}"
        return f"http://{self.lan_ip}:{self.port}"

    def notify_table_change(self, table_id: int | None = None, table_code: str | None = None, event: str = "refresh", data: Any = None) -> None:
        payload = data if data is not None else {"table_id": table_id, "table_code": table_code}
        self.broker.publish("admin", event, payload)
        if not table_code and table_id:
            with self.db.connect() as conn:
                row = conn.execute("SELECT code FROM tables WHERE id=?", (table_id,)).fetchone()
                if row:
                    table_code = row["code"]
        if table_code:
            self.broker.publish(f"table:{table_code}", event, payload)


def make_handler(ctx: AppContext) -> type[BaseHTTPRequestHandler]:
    """Tạo class Handler gắn với AppContext cụ thể (tiện cho cả chạy thật và unit test)."""

    class RequestHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Giữ log gọn gàng, dễ đọc cho chủ quán
            pass

        # ---------------- Helpers đọc/ghi HTTP ----------------

        def _send_bytes(self, status: int, content_type: str, body: bytes, extra_headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: Any, extra_headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(status, "application/json; charset=utf-8", raw, extra_headers)

        def _send_error_json(self, status: int, message: str) -> None:
            self._send_json(status, {"error": message})

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            if length > 6 * 1024 * 1024:
                raise ValueError("Dữ liệu gửi lên quá lớn (tối đa 6MB).")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
                return data if isinstance(data, dict) else {}
            except Exception as exc:
                raise ValueError("Dữ liệu JSON không hợp lệ.") from exc

        def _extract_admin_token(self, query: dict[str, list[str]]) -> str:
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                return auth[7:].strip()
            if "token" in query and query["token"]:
                return query["token"][0].strip()
            raw_cookie = self.headers.get("Cookie", "")
            if raw_cookie:
                c = cookies.SimpleCookie()
                c.load(raw_cookie)
                if "admin_token" in c:
                    return c["admin_token"].value
            return ""

        def _require_admin(self, query: dict[str, list[str]]) -> bool:
            token = self._extract_admin_token(query)
            if verify_admin_token(token, ctx.db.get_auth_secret()):
                return True
            self._send_error_json(401, "Phiên đăng nhập quản lý đã hết hạn hoặc chưa đăng nhập.")
            return False

        def _serve_file(self, base_folder: str, rel_path: str) -> None:
            safe_rel = os.path.normpath(rel_path).lstrip("\\/")
            if safe_rel.startswith("..") or os.path.isabs(safe_rel):
                self._send_error_json(403, "Truy cập bị từ chối.")
                return
            full_path = os.path.abspath(os.path.join(base_folder, safe_rel))
            if not full_path.startswith(os.path.abspath(base_folder)) or not os.path.isfile(full_path):
                self._send_error_json(404, "Không tìm thấy tệp.")
                return
            ctype, _ = mimetypes.guess_type(full_path)
            if full_path.endswith(".svg"):
                ctype = "image/svg+xml"
            elif full_path.endswith(".js"):
                ctype = "application/javascript; charset=utf-8"
            elif full_path.endswith(".css"):
                ctype = "text/css; charset=utf-8"
            elif full_path.endswith(".html"):
                ctype = "text/html; charset=utf-8"
            elif not ctype:
                ctype = "application/octet-stream"
            with open(full_path, "rb") as f:
                data = f.read()
            headers = {"Cache-Control": "public, max-age=300"} if base_folder == UPLOAD_DIR else {"Cache-Control": "no-cache"}
            self._send_bytes(200, ctype, data, headers)

        def _serve_upload(self, filename: str) -> None:
            safe_name = os.path.basename(filename)
            if not safe_name or safe_name != filename or ".." in filename:
                self._send_error_json(403, "Truy cập bị từ chối.")
                return
            full_path = os.path.abspath(os.path.join(UPLOAD_DIR, safe_name))
            if os.path.isfile(full_path):
                return self._serve_file(UPLOAD_DIR, safe_name)
            rec = ctx.db.get_uploaded_file(safe_name)
            if not rec:
                return self._send_error_json(404, "Không tìm thấy ảnh.")
            raw = base64.b64decode(rec["data_base64"])
            self._send_bytes(200, rec["content_type"], raw, {"Cache-Control": "public, max-age=86400"})

        def _serve_sse(self, channel: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            q = ctx.broker.subscribe(channel)
            try:
                self.wfile.write(b"event: connected\ndata: {\"ok\": true}\n\n")
                self.wfile.flush()
                while True:
                    try:
                        msg = q.get(timeout=20)
                        self.wfile.write(msg.encode("utf-8"))
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                ctx.broker.unsubscribe(channel, q)

        # ---------------- GET Router ----------------

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            # Trang HTML & Static
            if path == "/health":
                return self._send_json(200, {"status": "ok", "db": "postgres" if ctx.db.is_postgres else "sqlite"})
            if path == "/" or path == "/index.html":
                return self._serve_file(STATIC_DIR, "index.html")
            if path == "/order" or path.startswith("/t/"):
                return self._serve_file(STATIC_DIR, "order.html")
            if path == "/admin":
                return self._serve_file(STATIC_DIR, "admin.html")
            if path == "/manifest.json":
                return self._serve_file(STATIC_DIR, "manifest.json")
            if path.startswith("/static/"):
                return self._serve_file(STATIC_DIR, path[len("/static/") :])
            if path.startswith("/uploads/"):
                return self._serve_upload(path[len("/uploads/") :])

            # Public APIs
            if path == "/api/public/bootstrap":
                table_code = (query.get("table") or [""])[0].strip()
                pub_settings = ctx.db.get_public_settings()
                menu = ctx.db.get_public_menu()
                tables_simple = [
                    {"id": t["id"], "code": t["code"], "name": t["name"], "area": t["area"], "status": t["status"]}
                    for t in ctx.db.list_tables_overview()
                ]
                table_detail = None
                if table_code:
                    tbl = ctx.db.get_table_by_code(table_code)
                    if tbl:
                        table_detail = ctx.db.get_table_session_detail(tbl["id"])
                        sess = table_detail.get("session")
                        if sess and sess.get("total_amount", 0) > 0:
                            table_detail["vietqr_url"] = ctx.build_vietqr_for_session(tbl["name"], sess["total_amount"])
                        else:
                            table_detail["vietqr_url"] = ""
                return self._send_json(
                    200,
                    {
                        "settings": pub_settings,
                        "menu": menu,
                        "tables": tables_simple,
                        "table_detail": table_detail,
                    },
                )

            m = re.fullmatch(r"/api/public/table/([^/]+)", path)
            if m:
                code = urllib.parse.unquote(m.group(1))
                tbl = ctx.db.get_table_by_code(code)
                if not tbl:
                    return self._send_error_json(404, "Không tìm thấy bàn này.")
                detail = ctx.db.get_table_session_detail(tbl["id"])
                sess = detail.get("session")
                detail["vietqr_url"] = (
                    ctx.build_vietqr_for_session(tbl["name"], sess["total_amount"])
                    if sess and sess.get("total_amount", 0) > 0
                    else ""
                )
                return self._send_json(200, detail)

            m = re.fullmatch(r"/api/public/table/([^/]+)/events", path)
            if m:
                code = urllib.parse.unquote(m.group(1))
                return self._serve_sse(f"table:{code}")

            # Admin APIs
            if not path.startswith("/api/admin"):
                return self._send_error_json(404, "Không tìm thấy đường dẫn.")

            if path == "/api/admin/me":
                token = self._extract_admin_token(query)
                ok = verify_admin_token(token, ctx.db.get_auth_secret())
                return self._send_json(200 if ok else 401, {"authenticated": ok})

            if not self._require_admin(query):
                return

            if path == "/api/admin/events":
                return self._serve_sse("admin")

            if path == "/api/admin/dashboard":
                host_hdr = self.headers.get("Host", "")
                return self._send_json(
                    200,
                    {
                        "tables": ctx.db.list_tables_overview(),
                        "open_requests": ctx.db.list_open_requests(),
                        "barista_queue": ctx.db.list_barista_queue(),
                        "settings": ctx.db.get_all_settings(),
                        "banks": VIETNAM_BANKS,
                        "network": {
                            "lan_url": f"http://{ctx.lan_ip}:{ctx.port}",
                            "base_url": ctx.get_base_url(host_hdr, self.headers.get("X-Forwarded-Proto", "")),
                            "port": ctx.port,
                        },
                    },
                )

            m = re.fullmatch(r"/api/admin/table/(\d+)", path)
            if m:
                try:
                    tid = int(m.group(1))
                    detail = ctx.db.get_table_session_detail(tid)
                    sess = detail.get("session")
                    detail["vietqr_url"] = (
                        ctx.build_vietqr_for_session(detail["table"]["name"], sess["total_amount"])
                        if sess and sess.get("total_amount", 0) > 0
                        else ""
                    )
                    return self._send_json(200, detail)
                except ValueError as exc:
                    return self._send_error_json(404, str(exc))

            if path == "/api/admin/categories":
                return self._send_json(200, ctx.db.list_categories())

            if path == "/api/admin/menu":
                return self._send_json(200, ctx.db.list_menu_items())

            if path == "/api/admin/toppings":
                return self._send_json(200, ctx.db.list_toppings())

            if path == "/api/admin/tables":
                return self._send_json(200, ctx.db.list_tables_overview())

            if path == "/api/admin/tables/qrs":
                base_url = (query.get("base_url") or [""])[0].strip().rstrip("/") or ctx.get_base_url(
                    self.headers.get("Host", ""), self.headers.get("X-Forwarded-Proto", "")
                )
                tables = ctx.db.list_tables_overview()
                out = []
                for t in tables:
                    order_url = f"{base_url}/order?table={urllib.parse.quote(t['code'])}"
                    svg = generate_qr_svg(order_url, module_size=6, border=3)
                    out.append({"id": t["id"], "code": t["code"], "name": t["name"], "area": t["area"], "url": order_url, "svg": svg})
                return self._send_json(200, {"base_url": base_url, "qrs": out})

            m = re.fullmatch(r"/api/admin/tables/(\d+)/qr\.svg", path)
            if m:
                tid = int(m.group(1))
                try:
                    detail = ctx.db.get_table_session_detail(tid)
                except ValueError as exc:
                    return self._send_error_json(404, str(exc))
                base_url = (query.get("base_url") or [""])[0].strip().rstrip("/") or ctx.get_base_url(
                    self.headers.get("Host", ""), self.headers.get("X-Forwarded-Proto", "")
                )
                order_url = f"{base_url}/order?table={urllib.parse.quote(detail['table']['code'])}"
                svg = generate_qr_svg(order_url, module_size=8, border=4)
                return self._send_bytes(200, "image/svg+xml; charset=utf-8", svg.encode("utf-8"))

            if path == "/api/admin/reports":
                start_d = (query.get("start_date") or [None])[0]
                end_d = (query.get("end_date") or [None])[0]
                return self._send_json(200, ctx.db.get_reports(start_d, end_d))

            if path == "/api/admin/reports/export.csv":
                start_d = (query.get("start_date") or [None])[0]
                end_d = (query.get("end_date") or [None])[0]
                csv_text = ctx.db.export_reports_csv(start_d, end_d)
                fname = f"doanh-thu-{start_d or 'hom-nay'}.csv"
                return self._send_bytes(
                    200,
                    "text/csv; charset=utf-8",
                    csv_text.encode("utf-8"),
                    {"Content-Disposition": f'attachment; filename="{fname}"'},
                )

            if path == "/api/admin/settings":
                return self._send_json(200, ctx.db.get_all_settings())

            return self._send_error_json(404, "API không tồn tại.")

        # ---------------- POST Router ----------------

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)

            try:
                body = self._read_json_body()
            except ValueError as exc:
                return self._send_error_json(400, str(exc))

            # Public POST
            if path == "/api/public/orders":
                try:
                    order_data, session_data = ctx.db.create_order(
                        table_code_or_id=str(body.get("table_code", "")).strip(),
                        items_payload=body.get("items") or [],
                        order_note=str(body.get("note", "")),
                        source="customer",
                    )
                    ctx.notify_table_change(
                        table_id=order_data["table_id"],
                        table_code=order_data["table_code"],
                        event="new_order",
                        data={
                            "table_id": order_data["table_id"],
                            "table_code": order_data["table_code"],
                            "table_name": order_data["table_name"],
                            "order": order_data,
                            "session_total": session_data["total_amount"],
                        },
                    )
                    settings = ctx.db.get_all_settings()
                    title, msg = format_new_order_message(order_data, session_data["total_amount"])
                    dispatch_phone_notifications(settings, title, msg, priority="high", tags="coffee,bell")
                    return self._send_json(
                        201,
                        {
                            "order": order_data,
                            "session": session_data,
                            "vietqr_url": ctx.build_vietqr_for_session(order_data["table_name"], session_data["total_amount"]),
                        },
                    )
                except ValueError as exc:
                    return self._send_error_json(400, str(exc))

            if path == "/api/public/service-request":
                try:
                    req_data = ctx.db.create_service_request(
                        table_code=str(body.get("table_code", "")).strip(),
                        request_type=str(body.get("request_type", "call_staff")).strip(),
                        message=str(body.get("message", "")),
                        payment_method=str(body.get("payment_method", "")),
                    )
                    ctx.notify_table_change(
                        table_id=req_data["table_id"],
                        table_code=req_data["table_code"],
                        event="service_request",
                        data=req_data,
                    )
                    settings = ctx.db.get_all_settings()
                    title, msg, prio = format_service_request_message(
                        req_data["table_name"],
                        req_data["request_type"],
                        req_data["message"],
                        req_data["payment_method"],
                        req_data["session_total"],
                    )
                    dispatch_phone_notifications(
                        settings,
                        title,
                        msg,
                        priority=prio,
                        tags="money_with_wings" if req_data["request_type"] == "request_bill" else "raising_hand",
                    )
                    vietqr = ""
                    if req_data["request_type"] == "request_bill" and req_data["session_total"] > 0:
                        vietqr = ctx.build_vietqr_for_session(req_data["table_name"], req_data["session_total"])
                    return self._send_json(201, {"request": req_data, "vietqr_url": vietqr})
                except ValueError as exc:
                    return self._send_error_json(400, str(exc))

            # Admin Auth
            if path == "/api/admin/login":
                pin = str(body.get("pin", "")).strip()
                if not ctx.db.verify_pin(pin):
                    return self._send_error_json(401, "Mã PIN không đúng. Mặc định ban đầu là 1234.")
                token = create_admin_token(ctx.db.get_auth_secret())
                cookie_header = f"admin_token={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800"
                return self._send_json(200, {"token": token}, {"Set-Cookie": cookie_header})

            if path == "/api/admin/logout":
                return self._send_json(
                    200,
                    {"ok": True},
                    {"Set-Cookie": "admin_token=; Path=/; HttpOnly; Max-Age=0"},
                )

            if not path.startswith("/api/admin"):
                return self._send_error_json(404, "API không tồn tại.")
            if not self._require_admin(query):
                return

            # Admin POST routes
            try:
                if path == "/api/admin/orders":
                    order_data, session_data = ctx.db.create_order(
                        table_code_or_id=body.get("table_id") or body.get("table_code") or "",
                        items_payload=body.get("items") or [],
                        order_note=str(body.get("note", "")),
                        source="staff",
                    )
                    ctx.notify_table_change(
                        table_id=order_data["table_id"],
                        table_code=order_data["table_code"],
                        event="staff_order",
                        data={"table_id": order_data["table_id"], "order": order_data},
                    )
                    return self._send_json(201, {"order": order_data, "session": session_data})

                m = re.fullmatch(r"/api/admin/order/(\d+)/status", path)
                if m:
                    res = ctx.db.update_order_status(int(m.group(1)), str(body.get("status", "")))
                    ctx.notify_table_change(table_id=res["table_id"], event="order_updated", data=res)
                    return self._send_json(200, res)

                m = re.fullmatch(r"/api/admin/order-item/(\d+)/status", path)
                if m:
                    res = ctx.db.update_order_item_status(int(m.group(1)), str(body.get("status", "")))
                    ctx.notify_table_change(table_id=res["table_id"], event="order_updated", data=res)
                    return self._send_json(200, res)

                m = re.fullmatch(r"/api/admin/request/(\d+)/resolve", path)
                if m:
                    res = ctx.db.resolve_service_request(int(m.group(1)))
                    ctx.notify_table_change(table_id=res["table_id"], event="request_resolved", data=res)
                    return self._send_json(200, res)

                m = re.fullmatch(r"/api/admin/table/(\d+)/discount", path)
                if m:
                    tid = int(m.group(1))
                    sess = ctx.db.apply_discount(
                        tid,
                        str(body.get("discount_type", "none")),
                        int(body.get("discount_value") or 0),
                    )
                    ctx.notify_table_change(table_id=tid, event="session_updated", data={"table_id": tid, "session": sess})
                    return self._send_json(200, sess)

                m = re.fullmatch(r"/api/admin/table/(\d+)/checkout", path)
                if m:
                    tid = int(m.group(1))
                    sess = ctx.db.checkout_table(
                        tid,
                        str(body.get("payment_method", "cash")),
                        str(body.get("note", "")),
                    )
                    ctx.notify_table_change(table_id=tid, event="table_checked_out", data={"table_id": tid, "session": sess})
                    return self._send_json(200, sess)

                m = re.fullmatch(r"/api/admin/table/(\d+)/close-empty", path)
                if m:
                    tid = int(m.group(1))
                    ctx.db.close_empty_session(tid)
                    ctx.notify_table_change(table_id=tid, event="table_checked_out", data={"table_id": tid})
                    return self._send_json(200, {"ok": True})

                if path == "/api/admin/table/move-merge":
                    res = ctx.db.move_or_merge_table(
                        int(body.get("source_table_id") or 0),
                        int(body.get("target_table_id") or 0),
                    )
                    ctx.notify_table_change(table_id=res["source_id"], event="table_moved", data=res)
                    ctx.notify_table_change(table_id=res["target_id"], event="table_moved", data=res)
                    return self._send_json(200, res)

                if path == "/api/admin/categories":
                    cat = ctx.db.save_category(body)
                    ctx.broker.publish("admin", "menu_updated", {"type": "category"})
                    return self._send_json(201, cat)

                if path == "/api/admin/menu":
                    item = ctx.db.save_menu_item(body)
                    ctx.broker.publish("admin", "menu_updated", {"type": "item"})
                    return self._send_json(201, item)

                m = re.fullmatch(r"/api/admin/menu/(\d+)/availability", path)
                if m:
                    item = ctx.db.toggle_menu_item_availability(int(m.group(1)), bool(body.get("is_available")))
                    ctx.broker.publish("admin", "menu_updated", {"type": "item", "item": item})
                    return self._send_json(200, item)

                if path == "/api/admin/toppings":
                    top = ctx.db.save_topping(body)
                    ctx.broker.publish("admin", "menu_updated", {"type": "topping"})
                    return self._send_json(201, top)

                if path == "/api/admin/tables":
                    tbl = ctx.db.save_table(body)
                    ctx.broker.publish("admin", "tables_updated", {"table": tbl})
                    return self._send_json(201, tbl)

                if path == "/api/admin/upload":
                    data_url = str(body.get("data_base64", ""))
                    match = re.match(r"^data:image/(png|jpeg|jpg|webp|gif);base64,(.+)$", data_url, re.IGNORECASE | re.DOTALL)
                    if not match:
                        return self._send_error_json(400, "Định dạng ảnh không hợp lệ (chỉ hỗ trợ PNG, JPG, WEBP, GIF).")
                    ext = match.group(1).lower()
                    if ext == "jpeg":
                        ext = "jpg"
                    raw_img = base64.b64decode(match.group(2))
                    if len(raw_img) > 3 * 1024 * 1024:
                        return self._send_error_json(400, "Ảnh quá nặng (tối đa 3MB).")
                    fname = f"item-{secrets.token_hex(8)}.{ext}"
                    b64_payload = re.sub(r"\s+", "", match.group(2))
                    ctype = f"image/{'jpeg' if ext == 'jpg' else ext}"
                    ctx.db.save_uploaded_file(fname, ctype, b64_payload)
                    with open(os.path.join(UPLOAD_DIR, fname), "wb") as f:
                        f.write(raw_img)
                    return self._send_json(201, {"url": f"/uploads/{fname}"})

                if path == "/api/admin/test-notify":
                    ok, msg = send_test_notification(ctx.db.get_all_settings(), str(body.get("channel", "")))
                    return self._send_json(200 if ok else 400, {"ok": ok, "message": msg})

            except ValueError as exc:
                return self._send_error_json(400, str(exc))

            return self._send_error_json(404, "API không tồn tại.")

        # ---------------- PUT & DELETE Router ----------------

        def do_PUT(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            if not path.startswith("/api/admin"):
                return self._send_error_json(404, "API không tồn tại.")
            if not self._require_admin(query):
                return
            try:
                body = self._read_json_body()
                if path == "/api/admin/settings":
                    updated = ctx.db.update_settings(body)
                    ctx.broker.publish("admin", "settings_updated", updated)
                    return self._send_json(200, updated)

                m = re.fullmatch(r"/api/admin/categories/(\d+)", path)
                if m:
                    res = ctx.db.save_category(body, int(m.group(1)))
                    ctx.broker.publish("admin", "menu_updated", {"type": "category"})
                    return self._send_json(200, res)

                m = re.fullmatch(r"/api/admin/menu/(\d+)", path)
                if m:
                    res = ctx.db.save_menu_item(body, int(m.group(1)))
                    ctx.broker.publish("admin", "menu_updated", {"type": "item"})
                    return self._send_json(200, res)

                m = re.fullmatch(r"/api/admin/toppings/(\d+)", path)
                if m:
                    res = ctx.db.save_topping(body, int(m.group(1)))
                    ctx.broker.publish("admin", "menu_updated", {"type": "topping"})
                    return self._send_json(200, res)

                m = re.fullmatch(r"/api/admin/tables/(\d+)", path)
                if m:
                    res = ctx.db.save_table(body, int(m.group(1)))
                    ctx.broker.publish("admin", "tables_updated", {"table": res})
                    return self._send_json(200, res)
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            return self._send_error_json(404, "API không tồn tại.")

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            query = urllib.parse.parse_qs(parsed.query)
            if not path.startswith("/api/admin"):
                return self._send_error_json(404, "API không tồn tại.")
            if not self._require_admin(query):
                return
            try:
                m = re.fullmatch(r"/api/admin/categories/(\d+)", path)
                if m:
                    ctx.db.delete_category(int(m.group(1)))
                    return self._send_json(200, {"ok": True})

                m = re.fullmatch(r"/api/admin/menu/(\d+)", path)
                if m:
                    ctx.db.delete_menu_item(int(m.group(1)))
                    return self._send_json(200, {"ok": True})

                m = re.fullmatch(r"/api/admin/toppings/(\d+)", path)
                if m:
                    ctx.db.delete_topping(int(m.group(1)))
                    return self._send_json(200, {"ok": True})

                m = re.fullmatch(r"/api/admin/tables/(\d+)", path)
                if m:
                    ctx.db.delete_table(int(m.group(1)))
                    ctx.broker.publish("admin", "tables_updated", {})
                    return self._send_json(200, {"ok": True})
            except ValueError as exc:
                return self._send_error_json(400, str(exc))
            return self._send_error_json(404, "API không tồn tại.")

    return RequestHandler


def run_server(port: int | None = None) -> None:
    listen_port = port or int(os.environ.get("PORT", "8000"))
    ctx = AppContext(DB_PATH, listen_port)
    server = ThreadingHTTPServer(("0.0.0.0", listen_port), make_handler(ctx))
    print("=" * 60)
    print("  HỆ THỐNG QR ORDER QUÁN CÀ PHÊ & TRÀ SỮA (0 ĐỒNG)")
    print("=" * 60)
    print(f"  • Máy tính tại quầy : http://127.0.0.1:{listen_port}/admin")
    print(f"  • Điện thoại (Wi-Fi): http://{ctx.lan_ip}:{listen_port}/admin")
    print(f"  • Trang chọn bàn    : http://{ctx.lan_ip}:{listen_port}/")
    print(f"  • Mã PIN mặc định   : 1234 (hãy đổi trong Cài đặt)")
    print("  Nhấn Ctrl+C để tắt máy chủ.")
    print("=" * 60)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nĐang tắt máy chủ an toàn...")
        server.shutdown()


if __name__ == "__main__":
    run_server()
