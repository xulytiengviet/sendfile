# SendFile LAN · 0.2.0 Pilot

Gửi ảnh, video và tài liệu trực tiếp từ điện thoại tới máy tính qua Wi-Fi/LAN bằng QR. Giao diện tiếng Việt, Navy, không tài khoản cloud. Lấy cảm hứng từ hai công cụ Python do người dùng cung cấp; không phân phối lại EXE hay mã nguồn gốc chưa xác nhận quyền.

## Bắt đầu trên Windows
1. Cài Python 3.10 trở lên (khuyến nghị 3.12), tải mã nguồn và giải nén.
2. Chạy start-windows.bat. Lần đầu cần Internet để cài thư viện; các lần sau có thể chạy offline.
3. Mở http://127.0.0.1:8080 trên máy nhận. Bấm Tạo phiên tiếp nhận.
4. Điện thoại cùng LAN quét QR bằng Camera, nhập họ tên, chọn nhiều tệp và bấm Gửi.
5. Tệp nằm tại thư mục SendFile_Inbox trong thư mục người dùng, phân theo ngày/phiên. Kiểm tra manifest.json sau khi hoàn tất.

Linux/macOS: python3 -m venv .venv; source .venv/bin/activate; pip install -r requirements.txt; python app.py.
Windows tùy chỉnh: .venv\Scripts\python.exe app.py --mode hcc --data "D:\TiepNhan_Cong_Dan" --ip 10.10.11.57 --port 8080
Chọn IP thật bằng ipconfig; IP trong ví dụ không phải địa chỉ được cung cấp sẵn. Cho phép inbound TCP 8080 chỉ từ VLAN/subnet cần thiết trong firewall; không mở cổng router ra Internet. Wi-Fi guest có AP/client isolation có thể không kết nối được. Có thể dùng --bind để giới hạn interface (nếu bind LAN IP riêng, dashboard loopback không truy cập được; mặc định 0.0.0.0).

## Chế độ
- home: không có hạn mức số tệp/loại/dung lượng cố định ở ứng dụng; giới hạn thực tế do đĩa, RAM metadata, trình duyệt, timeout, 30 phút cho bắt đầu mỗi yêu cầu và 16 kết nối đồng thời. Không hỗ trợ resume giữa một tệp, chỉ retry từng tệp trong phiên đang mở.
- hcc: allowlist đuôi tệp, 200 MiB/tệp, 1 GiB/phiên, 100 tệp. Không phải kiểm tra nội dung/chống malware. Không tự thực thi tệp. Cần antivirus/quarantine trước khi xử lý.
- QR riêng cho phiên, token ngẫu nhiên, thu hồi, quản trị loopback, không có endpoint tải tệp đã gửi. QR in cho từng phiên có thời hạn; QR URL cố định chỉ dành cho hướng dẫn/dịch vụ công.
- Truyền raw theo block 1 MiB, SHA-256 tính phía nhận (không phải xác minh end-to-end), tên tệp an toàn, ID tránh trùng khi retry sau mất phản hồi, lưu tệp gốc. PDF A4 150 dpi theo nhóm tối đa 12 ảnh, giữ hướng EXIF; HEIC/HEIF có thể không đọc được nếu thiếu codec; cảnh báo giữ nguyên. PDF không thay thế tệp gốc, không OCR.
- Phiên nằm trong RAM; khởi động lại mất token. Tệp đã lưu vẫn còn; phiên dang dở có thể không có manifest. Không có tự động xóa dữ liệu; đơn vị phải quy định lưu trữ, phân quyền và xử lý tệp dang dở.
- Không có tải máy tính → điện thoại trong bản này; trọng tâm là nhận hồ sơ.

## An toàn và triển khai HCC
HTTP không mã hóa và Wi-Fi chung không đồng nghĩa an toàn. Không dùng hồ sơ thật ở mạng công cộng khi chưa bảo mật. Chạy HTTPS với --cert cert.pem --key key.pem, chứng thư phải tin cậy trên cả điện thoại và máy nhận và có SAN đúng IP (hoặc triển khai DNS/reverse proxy phù hợp sau khi điều chỉnh cấu hình). Phân vùng khách, ACL chỉ tới máy nhận/cổng dịch vụ; không tắt cách ly mạng trên toàn hệ thống. Hạn chế tài khoản OS, ACL thư mục, antivirus, chính sách lưu/xóa, kiểm thử độc lập. Không tự động nộp hồ sơ lên cổng dịch vụ công, không phải hệ thống đã được chứng nhận. Chỉ thí điểm với dữ liệu giả cho tới khi được phê duyệt. 

## Website
GitHub Pages dự kiến dùng thư mục docs/ (Settings > Pages > Deploy from a branch > main > /docs). Pages là cổng thiết lập hồ sơ địa điểm (localStorage riêng trình duyệt), mở dashboard localhost bằng điều hướng trực tiếp. Không gọi API LAN từ Pages, không lưu token, không tải hồ sơ. WebApp thực chạy trên máy nhận.

## Kiểm thử
python -m unittest discover -s tests -v
CI dự kiến trên Windows/Linux/macOS; xem Actions để kiểm tra kết quả thực tế. Bản pilot chưa tuyên bố Stable.

## Cổng cấu hình v0.2
- https://xulytiengviet.github.io/sendfile/ : nhập tên trạm, IPv4, port, HTTP/HTTPS và chế độ. Lưu một cấu hình tại trình duyệt; bấm Mở trạm để chuyển sang dashboard local. Thông số chỉ là đề xuất qua fragment, cần xác nhận Áp dụng trên máy nhận. Port/giao thức phải trùng tham số khởi động. Không có tự phát hiện LAN từ Pages.
- start-windows.bat --open-browser : chạy và mở dashboard trực tiếp, không cần Internet sau khi cài dependency. Chế độ mặc định home; --mode hcc để khởi động HCC. Nếu cần đổi port/HTTPS/thư mục, dừng tiến trình rồi khởi động với tham số tương ứng.
- Dashboard: đổi IP (phải thuộc máy nhận), mode và tên trạm tại chỗ. Áp dụng thu hồi toàn bộ QR; từ chối nếu có lượt truyền đang chạy. Cấu hình runtime không ghi vào đĩa. Reset trạm tự phát hiện IP hiện tại, khôi phục chế độ lúc khởi động, xóa token và giữ dữ liệu. Sau reset kiểm tra IP, đặc biệt khi dùng VPN/nhiều card mạng hoặc IP loopback. Reset ở Pages chỉ xóa cấu hình trình duyệt, không thu hồi token máy chủ; trước khi rời nơi cũ hãy reset tại dashboard hoặc dừng server. Nếu dùng TLS, chứng thư phải hợp lệ cho IP mới và localhost.
- Không tự phát hiện đổi SSID: chủ động Reset khi đổi mạng. Không dùng IP cũ hoặc QR đã in. Cấu hình trình duyệt không chứa tên công dân, token hay thư mục dữ liệu.
