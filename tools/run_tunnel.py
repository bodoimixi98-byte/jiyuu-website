"""Run a remotely managed Cloudflare Tunnel and its loopback-only API together."""

from getpass import getpass
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from payos_core import Config
from server import JiyuApp, make_handler, validate_server_config


def main() -> int:
    cfg = Config.from_env(ROOT)
    if cfg.app_base_url != "https://jiyuu.io.vn" or cfg.port != 149 or cfg.payos_mock:
        sys.exit("Kiểm tra APP_BASE_URL=https://jiyuu.io.vn, PORT=149 và PAYOS_MOCK=0 trong .env.")
    validate_server_config(cfg)
    local = ROOT / ".local"
    exe = local / "cloudflared.exe"
    if not exe.is_file():
        installed = shutil.which("cloudflared")
        if not installed:
            sys.exit("Không tìm thấy cloudflared. Xem README.md.")
        exe = Path(installed)
    print("Kênh thanh toán:", ", ".join(cfg.payment_methods) or "Chỉ liên hệ")
    token_file = local / "tunnel-token.txt"
    cmd = [str(exe), "tunnel", "--no-autoupdate", "run"]
    # Pass only the connector credential to cloudflared, never the application's .env.
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "TEMP", "TMP", "USERPROFILE", "SYSTEMROOT", "WINDIR", "LOCALAPPDATA",
        "APPDATA", "HOMEDRIVE", "HOMEPATH", "PROGRAMDATA", "SYSTEMDRIVE", "COMSPEC",
    }}
    if token_file.is_file():
        cmd.extend(["--token-file", str(token_file)])
    else:
        token = getpass("Dán riêng token của tunnel jiyuu-api (ẩn khi nhập): ").strip()
        if not token or any(c.isspace() for c in token):
            sys.exit("Cần phần token ở cuối lệnh Cloudflare, không dán cả lệnh.")
        env["TUNNEL_TOKEN"] = token

    app = JiyuApp(cfg)
    with ThreadingHTTPServer(("127.0.0.1", cfg.port), make_handler(app)) as httpd:
        stop = app.start_reconciliation()
        print("API http://127.0.0.1:149/api/health · Nhấn Ctrl+C để dừng cả hai tiến trình.")
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            with subprocess.Popen(cmd, env=env, cwd=ROOT) as tunnel:
                try:
                    return tunnel.wait()
                except KeyboardInterrupt:
                    if tunnel.poll() is None:
                        tunnel.terminate()
                    return 0
        finally:
            stop.set()
            httpd.shutdown()
            thread.join()


if __name__ == "__main__":
    sys.exit(main())
