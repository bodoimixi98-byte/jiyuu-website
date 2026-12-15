# Hướng Dẫn Cấu Trúc Thư Mục & Chỉnh Sửa Website Jiyu

Toàn bộ mã nguồn đã được gom gọn, dùng **tone xanh ngọc (`#46edc5`)** đồng bộ trên mọi trang và chú thích chi tiết bằng tiếng Việt để bạn dễ dàng tự sửa mà không sợ lỗi giao diện hay mất tính năng thanh toán payOS.

---

## 1. Thư mục `giao_dien/` — Toàn bộ giao diện & chức năng trình duyệt
Bạn chỉ cần chỉnh sửa các tệp trong thư mục này, sau đó chạy `python tools/build_site.py` để tự động xuất bản ra `dist/` và đồng bộ lại `HTML/`.

| Tệp tin | Chức năng chính | Khi nào cần sửa? |
|---|---|---|
| `giao_dien/tone_xanh_ngoc.css` | Bảng màu xanh ngọc (`--jade`, `--hover`, thẻ gradient `#162b2b → #0f1e21`), cỡ chữ, bo góc và bố cục của **cả 3 trang**. | Đổi tông màu, cỡ chữ, bo góc thẻ, khoảng cách trên PC/điện thoại. |
| `giao_dien/khung_trang.html` | Khung vỏ dùng chung gồm: thanh menu đầu trang, nút mua nhanh, chân trang và bộ icon SVG. | Đổi tên thương hiệu, thêm link trên menu chính, sửa chữ bản quyền ở chân trang. |
| `giao_dien/khung_thanh_toan.html` | Khối giao diện thanh toán payOS / VietQR dùng chung cho Trang chủ và Trang Tài khoản AI. | Đổi chữ bước thanh toán, ghi chú nhận hàng, link Facebook/Zalo khi đặt mua thủ công. |
| `giao_dien/dung_chung.js` | JavaScript dùng chung: mở menu điện thoại, giỏ hàng tạm (`localStorage`), đồng bộ đăng nhập, gọi API tạo link QR payOS. | Sửa cách xử lý giỏ hàng, thông báo khi nhấn nút thêm giỏ hoặc chuyển hướng payOS. |
| `giao_dien/trang_chu.html` | Nội dung & JS riêng của **Trang chủ Mod Việt Hóa Attack on Titan 3** (thư viện ảnh, thông số, hướng dẫn, FAQ, khung tải Mod). | Sửa mô tả bản Mod AOT 3, các bước cài đặt, câu hỏi thường gặp (FAQ). |
| `giao_dien/tai_khoan_ai.html` | Nội dung & JS riêng của **Trang Tài khoản AI Pro** (hiển thị lưới sản phẩm từ `products.json`, nút mua ngay & thêm giỏ). | Đổi cách hiển thị thẻ gói AI Pro hoặc mô tả phụ đề đầu trang danh mục. |
| `giao_dien/dang_nhap.html` | Nội dung & JS riêng của **Trang Đăng nhập / Đăng ký / Giỏ hàng / Lịch sử đơn hàng**. | Sửa quyền lợi tài khoản, giao diện tab giỏ hàng hoặc danh sách đơn đã mua. |
| `giao_dien/phong_chu_va_hoa_tiet.css` | Dữ liệu nhúng sẵn phông chữ (Inter, Oswald) & họa tiết nhiễu hạt cho ảnh bìa. | Hầu như không cần sửa. |
| `giao_dien/anh_thu_vien.json` | 5 ảnh xem trước game Attack on Titan 3 đã mã hóa sẵn dạng `data:webp`. | Chỉ sửa nếu muốn thay 5 ảnh xem trước ngoài trang chủ. |
| `giao_dien/bo_lap_ghep.py` | Trình ghép các tệp trên + `products.json` + thẻ SEO Google (`canonical`, `Product`, `FAQPage`) thành HTML hoàn chỉnh. | Khi muốn đổi tiêu đề/mô tả SEO Google hoặc thêm trang mới. |

---

## 2. Thư mục `may_chu/` — Xử lý API, Bảo mật, Database & payOS
Các tệp Python chịu trách nhiệm bảo vệ tệp Mod, tạo mã QR payOS, quản lý tài khoản khách hàng và giỏ hàng:

| Tệp tin | Chức năng chính |
|---|---|
| `may_chu/__init__.py` | Khai báo gói mô-đun `may_chu`. |
| `may_chu/cau_hinh.py` | Đọc cấu hình từ tệp `.env` (mã `PAYOS_CLIENT_ID`, `PAYOS_API_KEY`, `PAYOS_CHECKSUM_KEY`, giá Mod mặc định, cổng chạy `149`, khóa bảo mật). |
| `may_chu/bao_mat.py` | Mã hóa mật khẩu (`PBKDF2`), ký phiên đăng nhập (`cookie`), ký vé tải Mod có thời hạn và đóng dấu bản quyền ẩn (watermark) vào tệp `.zip` cho từng người mua. |
| `may_chu/du_lieu.py` | Quản lý cơ sở dữ liệu SQLite (`data/orders.db`): bảng `users` (tài khoản), `cart_items` (giỏ hàng đã lưu), `orders` (đơn hàng & lịch sử mua), `download_logs` (lịch sử tải). |
| `may_chu/payos_api.py` | Tạo chữ ký HMAC-SHA256 chuẩn payOS v2, gọi API `api-merchant.payos.vn` để lấy link thanh toán QR và xác thực webhook khi tiền về. |

> Tệp `server.py` ở thư mục gốc dùng `may_chu/*` và `giao_dien/bo_lap_ghep.py` để tiếp nhận các yêu cầu HTTP/API từ người dùng, còn `payos_core.py` là cầu nối tương thích.

---

## 3. Các thư mục & tệp cấu hình khác

| Đường dẫn | Vai trò |
|---|---|
| `products.json` | Danh sách các gói **Tài khoản AI Pro** (`id`, `title`, `price`, `amount`, `image`, `note`). Sửa giá/tên AI trực tiếp ở đây. |
| `IMAGE/` | Chứa logo/ảnh minh họa dùng cho các gói sản phẩm và ảnh bìa chia sẻ (`levi.webp`). |
| `storage/` | Chứa file gốc `AOT3-VietHoa-Jiyuu.zip.zip` (tệp bí mật, chỉ khách trả tiền qua payOS mới được cấp bản đóng dấu tải về). |
| `data/` | Chứa cơ sở dữ liệu `orders.db` lưu tài khoản khách, giỏ hàng và lịch sử đơn hàng. |
| `cloudflare/worker.mjs` | Cloudflare Worker giúp định tuyến `/api/*` về máy chủ nội bộ qua Cloudflare Tunnel và phục vụ trang tĩnh siêu nhanh. |
| `tools/build_site.py` | Lệnh dựng toàn bộ website ra `dist/` và đồng bộ `HTML/`. |
| `tools/run_tunnel.py` | Khởi chạy đồng thời máy chủ API (`127.0.0.1:149`) và Cloudflare Tunnel ra tên miền `https://jiyuu.io.vn/`. |
| `Bat-Jiyuu.cmd` | Nhấn đúp để bật nhanh máy chủ + kết nối tên miền `jiyuu.io.vn`. |

---

## 4. Mẹo chỉnh sửa nhanh cho người mới

1. **Đổi giá Mod AOT 3:** Sửa `PRODUCT_PRICE` trong tệp `.env` (chạy live) và tham số giá ở `tools/build_site.py` (trang tĩnh build sẵn).
2. **Thêm/sửa gói Tài khoản AI Pro:** Mở `products.json` hoặc chạy `python tools/add_product.py` để thêm sản phẩm mới.
3. **Đổi màu xanh ngọc chủ đạo:** Mở `giao_dien/tone_xanh_ngoc.css`, thay 2 dòng đầu `--jade` và `--hover`.
4. **Sau khi sửa giao diện:** Chạy lệnh:
   ```powershell
   python tools/build_site.py
   ```
   để xuất lại trang web sạch sẽ, rồi chạy kiểm thử bằng `python -m unittest discover -s tests -v`.
