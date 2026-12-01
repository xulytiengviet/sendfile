"""SendFile LAN: local-only file receiver. Python 3.10+."""
import argparse
import base64
import datetime as dt
import hashlib
import io
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import qrcode
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent
CHUNK = 1024 * 1024
RESERVE = 256 * CHUNK
TTL = 30 * 60
ALLOW = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif", ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".mp4", ".mov"}
IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic", ".heif"}
Image.MAX_IMAGE_PIXELS = 35_000_000


def slug(value, default="tep", limit=70):
    value = unicodedata.normalize("NFKD", value.replace("đ", "d").replace("Đ", "D"))
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_-")[:limit] or default


def local_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def qr_png(content):
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=4)
    q.add_data(content)
    q.make(fit=True)
    out = io.BytesIO()
    q.make_image(fill_color="#0F294A", back_color="white").save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def pdf_a4(folder, records):
    """Preserve originals; convert supported still images into bounded A4 volumes."""
    pages, outputs, warnings = [], [], []
    def flush():
        if not pages:
            return
        name = "Anh_A4_%03d.pdf" % (len(outputs) + 1)
        tmp = folder / (name + ".part")
        try:
            pages[0].save(tmp, "PDF", resolution=150, save_all=True, append_images=pages[1:])
            tmp.replace(folder / name)
            outputs.append(name)
        finally:
            tmp.unlink(missing_ok=True)
            for p in pages:
                p.close()
            pages.clear()
    for rec in records:
        if Path(rec["stored"]).suffix.lower() not in IMAGES:
            continue
        try:
            with Image.open(folder / rec["stored"]) as raw:
                if raw.width * raw.height > Image.MAX_IMAGE_PIXELS:
                    raise ValueError("Ảnh quá lớn để chuyển PDF")
                pic = ImageOps.exif_transpose(raw).convert("RGB")
                pic.thumbnail((1160, 1674), Image.Resampling.LANCZOS)
                page = Image.new("RGB", (1240, 1754), "white")
                page.paste(pic, ((1240-pic.width)//2, (1754-pic.height)//2))
                pic.close()
                pages.append(page)
        except Exception:
            warnings.append(rec["stored"] + ": giữ nguyên tệp, không chuyển được PDF")
        if len(pages) >= 12:
            flush()
    flush()
    return outputs, warnings


class APIError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class Server(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, config):
        super().__init__(address, Handler)
        self.cfg = config
        self.sessions = {}
        self.lock = threading.RLock()
        self.slots = threading.BoundedSemaphore(16)
        self.admin = secrets.token_urlsafe(32)
        self.hosts = {"localhost", "127.0.0.1", config.ip}
        self.data = Path(config.data).expanduser().resolve()
        self.data.mkdir(parents=True, exist_ok=True)
        self.scheme = "https" if config.cert else "http"
        self.url = f"{self.scheme}://{config.ip}:{self.server_port}"
        self.initial = (config.ip, config.mode, self.data)
        self.org = "SendFile LAN"
    def settings(self):
        return {"ip": self.cfg.ip, "mode": self.cfg.mode, "data": str(self.data),
                "org": self.org, "port": self.server_port, "scheme": self.scheme,
                "url": self.url, "detected_ip": local_ip(), "version": "0.2.0"}
    def change_settings(self, body, reset=False):
        with self.lock:
            if any(s["busy"] for s in self.sessions.values()):
                raise APIError("Đang truyền tệp; đợi hoàn tất rồi đổi cấu hình.", 409)
            if reset:
                ip, mode, data = self.initial
                org = "SendFile LAN"
                # Re-detect the current network rather than reuse an old startup IP.
                ip = local_ip()
            else:
                raw = body.get("ip", "")
                if not isinstance(raw, str):
                    raise APIError("IPv4 không hợp lệ")
                try:
                    addr = ipaddress.IPv4Address(raw or local_ip())
                    if not (addr.is_private or addr.is_link_local) or addr.is_multicast or addr.is_unspecified:
                        raise ValueError()
                    ip = str(addr)
                except ValueError:
                    raise APIError("Chỉ chấp nhận IPv4 nội bộ")
                mode = body.get("mode")
                org = body.get("org")
                if mode not in ("home", "hcc") or not isinstance(org, str) or not org.strip() or len(org)>120:
                    raise APIError("Chế độ hoặc tên địa điểm không hợp lệ")
                org = org.strip()
                # Keep the startup storage directory; browser profiles cannot redirect writes.
                data = self.data
            # Verify the requested LAN address belongs to this machine.
            if not reset:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                        probe.bind((ip, 0))
                except OSError:
                    raise APIError("IP chưa thuộc máy nhận. Kiểm tra ipconfig hoặc tự phát hiện.")
            self.sessions.clear()
            self.cfg.ip, self.cfg.mode, self.data, self.org = ip, mode, data, org
            self.hosts = {"localhost", "127.0.0.1", ip}
            self.url = f"{self.scheme}://{ip}:{self.server_port}"
            return self.settings()
    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise
    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    def setup(self):
        super().setup()
        self.connection.settimeout(45)
    def log_message(self, *args):
        pass  # Do not log tokens, IP addresses, citizen names or file names.
    def respond(self, status, data, mime="application/json; charset=utf-8"):
        if isinstance(data, dict):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(data)
    def check_host(self):
        host = self.headers.get("Host", "").lower()
        hosts = {f"{h}:{self.server.server_port}" for h in self.server.hosts}
        if (self.server.scheme, self.server.server_port) in (("http",80),("https",443)):
            hosts |= self.server.hosts
        if host not in hosts:
            raise APIError("Host không hợp lệ", 403)
        if self.command == "POST":
            origin = self.headers.get("Origin")
            if origin and origin != self.server.scheme + "://" + host:
                raise APIError("Nguồn truy cập không hợp lệ", 403)
            if self.headers.get("Sec-Fetch-Site") not in (None, "same-origin", "none"):
                raise APIError("Không chấp nhận yêu cầu khác nguồn", 403)
    def local_admin(self, write=False):
        if not ipaddress.ip_address(self.client_address[0]).is_loopback or self.headers.get("Host", "").split(":")[0] not in {"localhost", "127.0.0.1"}:
            raise APIError("Quản trị chỉ trên máy nhận", 403)
        if write and not secrets.compare_digest(self.headers.get("X-Admin", ""), self.server.admin):
            raise APIError("Phiên quản trị không hợp lệ", 403)
    def length(self):
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length") or []) != 1:
            raise APIError("Cần Content-Length duy nhất", 411)
        try:
            n = int(self.headers["Content-Length"])
            if n < 0:
                raise ValueError()
            return n
        except ValueError:
            raise APIError("Dung lượng không hợp lệ")
    def body_json(self):
        n = self.length()
        if n > 16384:
            raise APIError("Yêu cầu quá lớn", 413)
        try:
            data = json.loads(self.rfile.read(n))
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (ValueError, UnicodeError):
            raise APIError("JSON không hợp lệ")
    def session(self):
        token = self.headers.get("X-Session", "")
        s = self.server.sessions.get(token)
        if not s or s["until"] < time.monotonic() or s["done"]:
            raise APIError("QR hết hạn hoặc đã hoàn tất. Xin mã mới.", 403)
        return s
    def do_GET(self):
        self.dispatch()
    def do_POST(self):
        self.dispatch()
    def dispatch(self):
        try:
            self.check_host()
            p = urlsplit(self.path).path
            if self.command == "GET":
                if p == "/":
                    self.local_admin()
                    html = (ROOT / "web/admin.html").read_text(encoding="utf-8").replace("__ADMIN__", self.server.admin)
                    return self.respond(200, html.encode(), "text/html; charset=utf-8")
                if p == "/api/config":
                    self.local_admin()
                    with self.server.lock:
                        return self.respond(200, self.server.settings())
                if p in ("/send", "/style.css"):
                    name = "send.html" if p == "/send" else "style.css"
                    mime = "text/html" if p == "/send" else "text/css"
                    return self.respond(200, (ROOT / "web" / name).read_bytes(), mime+"; charset=utf-8")
                raise APIError("Không tìm thấy", 404)
            if p in ("/api/config", "/api/reset"):
                self.local_admin(True)
                body = self.body_json()
                return self.respond(200, self.server.change_settings(body, reset=p=="/api/reset"))
            if p in ("/api/new", "/api/qr", "/api/revoke"):
                self.local_admin(True)
                body = self.body_json()
                if p == "/api/qr":
                    content = str(body.get("content", "")).strip()
                    if not content or len(content.encode()) > 1800:
                        raise APIError("Nội dung QR tối đa 1800 byte UTF-8")
                    return self.respond(200, {"qr": qr_png(content)})
                with self.server.lock:
                    sessions = self.server.sessions
                    for k in list(sessions):
                        if not sessions[k]["busy"] and (sessions[k]["done"] or sessions[k]["until"] < time.monotonic()):
                            del sessions[k]
                    if p == "/api/revoke":
                        for s in sessions.values():
                            s["until"] = 0
                        return self.respond(200, {"ok": True})
                    if len(sessions) >= 32:
                        raise APIError("Quá nhiều phiên đang mở", 429)
                    token = secrets.token_urlsafe(32)
                    link = self.server.url + "/send#" + token
                    sessions[token] = dict(until=time.monotonic()+TTL, done=False, busy=False, folder=None, name=None, records=[], total=0)
                return self.respond(200, {"url": link, "qr": qr_png(link), "minutes": 30, "mode": self.server.cfg.mode})
            if p not in ("/api/start", "/api/upload", "/api/finish"):
                raise APIError("Không tìm thấy", 404)
            with self.server.lock:
                s = self.session()
                if s["busy"]:
                    raise APIError("Phiên đang xử lý", 409)
                s["busy"] = True
            try:
                if p == "/api/start":
                    body = self.body_json()
                    name = str(body.get("name", "")).strip()
                    if not name or len(name) > 120:
                        raise APIError("Nhập họ tên (1–120 ký tự)")
                    if s["folder"] is not None:
                        if s["name"] != name:
                            raise APIError("Phiên đã có người gửi", 409)
                    else:
                        day = dt.date.today().isoformat()
                        folder = self.server.data / day / (day+"_"+slug(name)+"_"+secrets.token_hex(6))
                        folder.mkdir(parents=True, exist_ok=False)
                        s["folder"], s["name"] = folder, name
                    return self.respond(200, {"ok": True, "mode": self.server.cfg.mode})
                if not s["folder"]:
                    raise APIError("Chưa bắt đầu phiên")
                if p == "/api/upload":
                    return self.upload(s)
                self.body_json()
                if not s["records"]:
                    raise APIError("Chưa có tệp")
                warnings, outputs = [], []
                try:
                    outputs, warnings = pdf_a4(s["folder"], s["records"])
                except Exception:
                    warnings.append("Không hoàn tất PDF; các tệp gốc vẫn được giữ.")
                manifest = {"received_at": dt.datetime.now().astimezone().isoformat(), "sender": s["name"], "files": s["records"], "pdf": outputs, "warnings": warnings}
                tmp = s["folder"] / "manifest.json.part"
                tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
                tmp.replace(s["folder"] / "manifest.json")
                s["done"] = True
                return self.respond(200, {"ok": True, "count": len(s["records"]), "pdf": outputs, "warnings": warnings, "receipt": s["folder"].name})
            finally:
                with self.server.lock:
                    s["busy"] = False
        except APIError as e:
            self.respond(e.status, {"error": str(e)})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            try:
                self.respond(500, {"error": "Lỗi xử lý cục bộ. Kiểm tra ổ đĩa và máy chủ."})
            except OSError:
                pass
    def upload(self, s):
        n = self.length()
        name = unquote(self.headers.get("X-Filename", ""), errors="strict").replace("\\", "/").split("/")[-1]
        file_id = self.headers.get("X-File-ID", "")
        if not re.fullmatch(r"[a-f0-9]{32}", file_id) or not name or len(name) > 255:
            raise APIError("Tên hoặc mã tệp không hợp lệ")
        for rec in s["records"]:
            if rec["id"] == file_id:
                if rec["bytes"] != n or rec["original"] != name:
                    raise APIError("Mã tệp đã dùng", 409)
                return self.respond(200, rec)
        ext = Path(name).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,12}", ext):
            ext = ""
        c = self.server.cfg
        if c.mode == "hcc" and ext not in ALLOW:
            raise APIError("Định dạng không được phép", 415)
        if c.mode == "hcc" and (n > 200*CHUNK or s["total"]+n > 1024*CHUNK or len(s["records"]) >= 100):
            raise APIError("Vượt hạn mức HCC (200 MiB/tệp, 1 GiB/phiên, 100 tệp)", 413)
        if shutil.disk_usage(s["folder"]).free < n + RESERVE:
            raise APIError("Không đủ dung lượng đĩa an toàn", 507)
        stored = "%05d_%s%s" % (len(s["records"])+1, slug(Path(name).stem), ext)
        target = s["folder"] / stored
        tmp = s["folder"] / (stored+".part")
        digest = hashlib.sha256()
        remaining = n
        try:
            with tmp.open("xb") as out:
                while remaining:
                    chunk = self.rfile.read(min(CHUNK, remaining))
                    if not chunk:
                        raise APIError("Kết nối gián đoạn", 400)
                    if shutil.disk_usage(s["folder"]).free < len(chunk)+RESERVE:
                        raise APIError("Ổ đĩa gần đầy", 507)
                    out.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
                out.flush()
                os.fsync(out.fileno())
            tmp.replace(target)
        finally:
            tmp.unlink(missing_ok=True)
        rec = dict(id=file_id, original=name, stored=stored, bytes=n, sha256=digest.hexdigest())
        s["records"].append(rec)
        s["total"] += n
        return self.respond(200, rec)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--ip", default=local_ip(), help="Địa chỉ IPv4 LAN của máy nhận")
    p.add_argument("--data", default=str(Path.home() / "SendFile_Inbox"))
    p.add_argument("--mode", choices=["home", "hcc"], default="home")
    p.add_argument("--cert", help="TLS certificate PEM")
    p.add_argument("--key", help="TLS private key PEM")
    p.add_argument("--bind", default="0.0.0.0", help="IPv4 interface to listen on")
    p.add_argument("--open-browser", action="store_true", help="Mở cổng quản trị trên trình duyệt")
    args = p.parse_args()
    ipaddress.IPv4Address(args.ip)
    if bool(args.cert) != bool(args.key):
        p.error("Cần cả --cert và --key")
    server = Server((args.bind, args.port), args)
    if args.cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(args.cert, args.key)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
    print(f"Quản trị: {server.scheme}://127.0.0.1:{server.server_port}")
    print(f"LAN: {server.url} | {args.mode} | Inbox: {server.data}")
    if args.open_browser:
        import webbrowser
        webbrowser.open(f"{server.scheme}://127.0.0.1:{server.server_port}/")
    if not args.cert:
        print("HTTP không mã hóa: chỉ dùng trên mạng tin cậy với dữ liệu không nhạy cảm.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

if __name__ == "__main__":
    main()
