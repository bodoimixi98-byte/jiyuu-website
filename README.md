# Jiyu — Thanh toán trực tiếp trên Windows

Xem [hướng dẫn đối chiếu tiền và bảo mật](THANH_TOAN_LOCAL.md) trước khi mở thanh toán. Chế độ `PAYMENT_MODE=local` hỗ trợ VietQR cho KienlongBank và Techcombank, nhận qua QR hoặc số ví MoMo, đối chiếu báo có từ tệp và gửi email. Đơn chờ đến khi máy nhận dữ liệu hợp lệ hoặc chủ shop kiểm tra rồi xác nhận. Không có kết nối trực tiếp tới tài khoản ngân hàng chỉ bằng số tài khoản.

## Triển khai jiyuu.io.vn

GitHub lưu mã nguồn. Cloudflare Workers phục vụ giao diện và chuyển các yêu cầu `/api/` đến `api.jiyuu.io.vn`. Cloudflare Tunnel nối tên miền phụ này đến Python trên máy Windows. Khi máy tắt, khách vẫn có thể xem trang và liên hệ qua Facebook hoặc Zalo. Cần giữ máy chạy và có mạng để xử lý thanh toán, webhook và tải file.

### Thiết lập một lần

1. Trong [Cloudflare](https://dash.cloudflare.com/), thêm `jiyuu.io.vn` với gói Free. Đối chiếu bản ghi với P.A Việt Nam, kể cả các tên miền phụ, email, TXT và trạng thái DNSSEC. Ghi lại cấu hình cũ để có thể khôi phục. Tại [P.A Việt Nam](https://access.pavietnam.vn/), trong **Thay đổi DNS**, dùng đúng cặp nameserver mà Cloudflare đã cấp cho tên miền. Chờ trạng thái **Active** theo [hướng dẫn DNS](https://developers.cloudflare.com/dns/zone-setups/full-setup/setup/).
2. Mở **Networking → Tunnels**, tạo tunnel `jiyuu-api` dùng `cloudflared`. Trong **Routes → Add route → Published application**, đặt hostname `api.jiyuu.io.vn` và dịch vụ HTTP `http://127.0.0.1:149`. Không mở cổng 149 trên router. Xem [hướng dẫn Tunnel](https://developers.cloudflare.com/tunnel/get-started/).
3. Tải [cloudflared](https://developers.cloudflare.com/tunnel/downloads/) vào `.local/cloudflared.exe` hoặc cài vào PATH. Khi khởi động, chỉ dán phần token cuối lệnh cài đặt của tunnel vào ô nhập ẩn trên máy. Có thể lưu riêng token ở `.local/tunnel-token.txt` nếu tài khoản Windows được bảo vệ. Không đưa token hoặc ảnh chụp lệnh lên GitHub.
4. Trên máy Windows đã có Python và Node.js, chạy các lệnh dưới đây từ thư mục dự án. `npm.cmd ci` cài các phiên bản trong tệp khóa. Nếu đã cài đúng phiên bản thì bỏ qua bước này.

```powershell
npm.cmd ci
npm.cmd run build
.\node_modules\.bin\wrangler.cmd deploy --dry-run
```

5. Sau khi tên miền hoạt động trên Cloudflare, kiểm tra lại các bản ghi `@` và `www`. Khi chuyển sang [Workers Custom Domains](https://developers.cloudflare.com/workers/configuration/routing/custom-domains/), chỉ thay những bản ghi web cũ trỏ GitHub Pages xung đột với hai tên này. Giữ bản ghi tunnel và các dịch vụ khác. Đăng nhập Wrangler đúng tài khoản sở hữu tên miền rồi triển khai.

```powershell
.\node_modules\.bin\wrangler.cmd login
npm.cmd run deploy
```

### Cập nhật website qua GitHub

Chỉnh sửa các tệp trong `giao_dien/` cho giao diện hoặc `cloudflare/worker.mjs` cho Worker, rồi đẩy mã lên nhánh `main` hoặc hợp nhất pull request vào nhánh này. Tệp `index.html` ở gốc chỉ là thông báo hỗ trợ của GitHub Pages. Cloudflare phục vụ `dist/index.html` do `tools/build_site.py` tạo ra.

[Deploy Jiyuu to Cloudflare](https://github.com/bodoimixi98-byte/jiyuu-website/actions/workflows/deploy-cloudflare.yml) kiểm thử, đóng gói và triển khai phiên bản Worker kèm tài sản tĩnh. Bước cuối kiểm tra mã commit trên trang chủ. Nếu kiểm thử thất bại, phiên bản cũ tiếp tục phục vụ. Nếu chỉ bước xác minh trang chủ thất bại, kiểm tra phiên bản ở Cloudflare trước khi chạy lại. Có thể chạy thủ công bằng **Run workflow** trên nhánh `main`.

Trong GitHub **Settings → Environments → cloudflare-production**, chỉ cho phép nhánh `main` triển khai. Biến `CLOUDFLARE_ACCOUNT_ID` chứa ID tài khoản. Secret `CLOUDFLARE_API_TOKEN` cần quyền chỉnh sửa Worker `jiyuu-website`. Không đưa khóa payOS, token Tunnel, tệp mod, cơ sở dữ liệu hoặc `.env` lên GitHub.

Quy trình này cập nhật Worker và giao diện. Các thay đổi DNS, tên miền và mã Python đang chạy trên Windows được quản lý riêng. Nếu sửa máy chủ, đồng bộ mã Python trên máy Windows và khởi động lại bằng `Bat-Jiyuu.cmd`.

### Khởi động trên máy Windows

Kiểm tra `.env` riêng trên máy, đặt `APP_BASE_URL=https://jiyuu.io.vn`, `PORT=149`, `PAYOS_MOCK=0` và `MOD_FILE_PATH` đúng với tên tệp thực tế. Thay các khóa đã công khai bằng khóa mới trong [payOS](https://my.payos.vn/). Chương trình từ chối bộ khóa cũ. Khởi động lại sau khi cập nhật `.env`.

```powershell
python -X utf8 tools/run_tunnel.py
```

Trên Windows, bạn cũng có thể nhấp đúp `Bat-Jiyuu.cmd` để chạy lệnh trên. Giữ cửa sổ mở. Nhấn Ctrl+C để dừng API và Tunnel. Không chạy thêm `server.py` cùng cổng. Kiểm tra [API công khai](https://jiyuu.io.vn/api/health) và [API trên máy](http://127.0.0.1:149/api/health). Chỉ khi dùng chế độ payOS, nếu `payosConfigured` và `modFileReady` là `true`, `payosMock` là `false`, hãy kiểm tra xác thực webhook trong payOS. Các cờ này chỉ kiểm tra cấu hình tại máy. Với chế độ local, kiểm tra `paymentMethods` và `modFileReady`. Trình duyệt đặt đơn cần giữ cookie để xem lại thông tin và nhận vé tải.

### Kiểm thử không tạo giao dịch thật

```powershell
python -X utf8 -m unittest discover -s tests -v
npm.cmd test
# Kiểm thử tích hợp dùng máy chủ tạm trên cổng riêng
npm.cmd run test:integration
```

## Thông tin chế độ cũ PAYMENT_MODE=payos

Các bước cấu hình khóa và webhook dưới đây chỉ áp dụng nếu bạn chủ động dùng lại payOS.

### 1. Cấu trúc tệp
- [HTML/Jiyu.html](HTML/Jiyu.html) bật biểu mẫu payOS khi API sẵn sàng. Khi thiếu khóa hoặc mất kết nối, khách có thể mua qua Facebook hoặc Zalo.
- [server.py](server.py): Máy chủ Python thuần (không cần cài thêm thư viện ngoài) xử lý tạo đơn payOS, nhận webhook, kiểm tra trạng thái đơn và phát file mod có watermark.
- [payos_core.py](payos_core.py): Xử lý chữ ký HMAC-SHA256 chuẩn payOS v2, lưu đơn SQLite, khóa trình duyệt tải lần đầu, nhúng watermark 3 lớp vào file `.zip` và gửi email SMTP (tùy chọn).
- [tools/trace_leak.py](tools/trace_leak.py): Công cụ giúp bạn quét file `.zip` bị lộ trên mạng để truy ra đúng mã đơn payOS & email đã tải file đó.
- [.env.example](.env.example): Mẫu cấu hình khóa payOS, đường dẫn file mod và email.

## 2. Các lớp bảo mật file đã tích hợp
1. **Không lộ link gốc:** File mod nằm trong thư mục `storage/` trên server, khách không bao giờ thấy link Google Drive/Mega.
2. **Vé tải ký HMAC + Hạn 24 giờ + Tối đa 3 lượt:** Vé tải (`orderCode.hmac`) chỉ cấp sau khi payOS xác nhận đã nhận đủ `25.000₫`.
3. **Khóa theo trình duyệt tải lần đầu:** Lần tải đầu tiên sẽ gắn cookie `HttpOnly` riêng cho trình duyệt đó. Nếu người mua copy link gửi cho người khác mở trên máy/trình duyệt khác, hệ thống sẽ từ chối.
4. **Đánh dấu bản quyền cá nhân (Forensic Watermark) cho mỗi đơn hàng:** Khi đặt file mod dạng `.zip` tại `storage/AOT3-VietHoa-Jiyu.zip`, server tự động tạo bản tải riêng cho từng đơn hàng (không sửa đổi file nhị phân của game) với 3 dấu vết:
   - Comment ẩn trong header file `.zip` (`JIYU-WM|...`)
   - Tệp metadata `.jiyu_license`
   - Watermark ẩn bằng ký tự zero-width trong `JIYU_BAN_QUYEN.txt`

## 3. Hướng dẫn cài đặt & chạy

### Bước 1: Tạo tệp `.env`
Sao chép `.env.example` thành `.env` và điền thông tin từ trang quản trị [my.payos.vn](https://my.payos.vn):
- `PAYOS_CLIENT_ID`
- `PAYOS_API_KEY`
- `PAYOS_CHECKSUM_KEY`
- Đổi `APP_SECRET` và `WATERMARK_SECRET` thành chuỗi ngẫu nhiên dài.
- Khi thử riêng trên máy, đặt `APP_BASE_URL=http://localhost:149` và `PAYOS_MOCK=1` với cơ sở dữ liệu thử riêng. Không chạy tunnel ở chế độ này.

### Bước 2: Đặt file mod vào thư mục `storage/`
Đặt tệp nén mod của bạn vào `storage/AOT3-VietHoa-Jiyu.zip` (hoặc chỉnh `MOD_FILE_PATH` trong `.env`). Khuyến nghị dùng định dạng `.zip` để bật tự động gắn watermark theo từng đơn hàng.

### Bước 3: Chạy máy chủ
```powershell
python server.py
```
Mở trình duyệt vào `http://localhost:149` nếu dùng cổng trong tệp mẫu.

### Bước 4: Cấu hình Webhook trên payOS (khi đưa lên mạng)
Trong kênh thanh toán tại `my.payos.vn`, cấu hình Webhook URL trỏ về:
```text
https://jiyuu.io.vn/api/payos-webhook
```
*(Ngoài webhook, khi payOS chuyển hướng khách về `returnUrl`, backend cũng tự gọi API `GET /v2/payment-requests/{orderCode}` để xác nhận ngay lập tức trong trường hợp webhook chậm hoặc test trên `localhost`.)*

### Bước 5: Kiểm tra nếu phát hiện file bị phát tán
```powershell
python tools/trace_leak.py duong-dan/toi/file-bi-leak.zip
```
Lệnh này sẽ giải mã watermark trong file (kể cả watermark ẩn trong `.txt`) và đối chiếu với `data/orders.db` để hiển thị mã đơn payOS, email, thời gian thanh toán và lịch sử IP tải file.
