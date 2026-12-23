# Hướng Dẫn Đưa Quán AMINO Lên Mạng Miễn Phí (Link Cố Định Vĩnh Viễn - 0 Đồng)

Sau khi làm xong 4 bước dưới đây, quán **AMINO** sẽ có **1 đường link cố định mãi mãi** (ví dụ `https://amino-cafe.onrender.com`).
- Không cần bật máy tính ở quán làm máy chủ.
- Khách dùng **4G/5G hay bất kỳ Wi-Fi nào** quét mã QR dán bàn đều vào được ngay.
- Chủ quán mở điện thoại ở nhà hay ở quán đều nhận đơn, đổi món, xem doanh thu bình thường.
- Dữ liệu thực đơn, hóa đơn, ảnh món ăn và cấu hình lưu bền vững trên **Neon PostgreSQL** miễn phí.

---

## Bước 1: Tạo Database miễn phí trên Neon.tech (2 phút)
1. Truy cập **https://neon.tech** và đăng ký miễn phí (chọn đăng nhập bằng Google hoặc GitHub).
2. Bấm **Create a project**:
   - Tên project: `amino-cafe`
   - Region (Khu vực): chọn **AWS Asia Pacific (Singapore)** để tốc độ nhanh nhất ở Việt Nam.
3. Sau khi tạo xong, bấm nút **Connect** và copy dòng **Connection string** (dạng `postgresql://neondb_owner:...@.../neondb?sslmode=require`).
4. Lưu giữ dòng này để dán vào Bước 3.

---

## Bước 2: Đưa code lên GitHub (2 phút)
1. Truy cập **https://github.com**, đăng nhập (hoặc tạo tài khoản miễn phí).
2. Bấm dấu **`+`** góc trên phải → chọn **New repository**:
   - Đặt tên: `amino-qr-order`
   - Chọn **Private** (khuyên dùng) hoặc **Public** → bấm **Create repository**.
3. Đưa toàn bộ file trong thư mục `C:\Users\Legion\.gemini\antigravity\scratch\quan-cafe-qr` lên kho đó:
   - *Cách dễ nhất không cần gõ lệnh:* Bấm dòng **uploading an existing file** trên GitHub → chọn tất cả file & thư mục (`static`, `tests`, `app.py`, `db.py`, `qr_gen.py`, `notifier.py`, `utils.py`, `requirements.txt`, `render.yaml`, `Procfile`, `.gitignore` — **không upload thư mục `data` và `__pycache__`**) → kéo thả vào → bấm **Commit changes**.
   - *Hoặc dùng Git trên máy:*
     ```bash
     git init
     git add .
     git commit -m "AMINO QR Order"
     git branch -M main
     git remote add origin https://github.com/<TEN_TAI_KHOAN>/amino-qr-order.git
     git push -u origin main
     ```

---

## Bước 3: Đưa web lên Render.com (3 phút)
1. Truy cập **https://render.com** → bấm **Get Started for Free** → đăng nhập bằng tài khoản **GitHub** vừa dùng ở Bước 2.
2. Ở trang chủ Render, bấm **New +** → chọn **Web Service**.
3. Chọn repository **`amino-qr-order`** → bấm **Connect**.
4. Kiểm tra và điền các ô sau:
   - **Name:** `amino-cafe` *(Đây chính là tên đường link cố định của quán: `https://amino-cafe.onrender.com` — nếu trùng tên thì thêm số hoặc tên phố, vd `amino-cafe-hn`)*.
   - **Region:** chọn **Singapore (Southeast Asia)**.
   - **Runtime:** `Python 3`
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:** `python app.py`
   - **Instance Type:** chọn **Free ($0/month)**.
5. Kéo xuống mục **Environment Variables** → bấm **Add Environment Variable**:
   - Biến 1: `DATABASE_URL` = *(dán nguyên chuỗi `postgresql://...` bạn đã copy ở Bước 1)*
   - Biến 2: `TZ_OFFSET_HOURS` = `7`
6. Bấm **Deploy Web Service**. Chờ khoảng 1–2 phút đến khi thấy trạng thái **`Live`** màu xanh lá là hoàn tất!

---

## Bước 4: In mã QR dán bàn & Giữ web luôn thức 24/7 (Miễn phí)
1. Mở đường link mới của bạn: `https://<ten-service-cua-ban>.onrender.com/admin`
2. Nhập mã PIN mặc định **`1234`**, vào **Cài đặt** để:
   - **Đổi mã PIN quản lý mới** ngay để bảo mật!
   - Nhập **Tài khoản VietQR** của quán.
   - Bật thông báo về điện thoại qua **ntfy.sh** hoặc **Telegram Bot**.
3. Vào **Menu & QR → Bàn & In mã QR** → kiểm tra ô Link gốc đã tự nhận là `https://<ten-service-cua-ban>.onrender.com` → bấm **In tất cả QR** để dán lên bàn!
4. **Mẹo giữ Render Free không bị ngủ (rất nên làm - 1 phút xong):**
   - Gói miễn phí của Render sẽ tự tạm nghỉ nếu 15 phút không có ai truy cập (khiến khách đầu tiên mở lại phải đợi ~30 giây).
   - Bạn vào **https://cron-job.org** (tạo tài khoản miễn phí) → bấm **Create cronjob**:
     - URL: `https://<ten-service-cua-ban>.onrender.com/health`
     - Lịch chạy: **Every 10 minutes** (hoặc chỉ bật trong khung giờ quán mở cửa).
   - Nhờ vậy web của quán luôn sẵn sàng mở ra trong 1 giây!
