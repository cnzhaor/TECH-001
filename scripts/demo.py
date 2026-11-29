"""Serve the TECH-001 presentation and run its existing offline replay."""

import argparse
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from urllib.parse import unquote, urlsplit
import webbrowser


ROOT = Path(__file__).resolve().parents[1]
SKU = "1018002071801/6194052738830"
OUTPUT = f"outputs/{SKU}"
EVIDENCE = f"evidence/{SKU}"
PUBLIC_FILES = {
    "demo/index.html",
    "demo/style.css",
    "demo/app.js",
    "samples/1688/export.json",
    "samples/1688/manifest.json",
    "samples/1688/images/0ed6d77a51da9abfe9672931206859903c95ce702342f00ac7db47dbaf9d76ae.jpeg",
    "samples/1688/images/56e37e5470bc34e91a4ad5b9c4fab773de5bcf15cd4be272919330d787d2e684.jpeg",
    "evidence/ozon-reference-review.md",
    f"{EVIDENCE}/facts.json",
    f"{EVIDENCE}/final-replay.json",
    f"{OUTPUT}/analysis/source-sheet.jpg",
    f"{OUTPUT}/analysis/candidates.json",
    f"{OUTPUT}/analysis/storyboard.json",
    f"{OUTPUT}/reference-generation/hero-base.png",
    f"{OUTPUT}/reference-generation/review.json",
    *(f"{OUTPUT}/suite-final/{name}" for name in (
        "01-hero.png", "02-detail.png", "03-dimensions.png", "04-dishes.png",
        "overview.png", "suite-manifest.json", "qa.md",
    )),
    *(f"scripts/{name}.py" for name in (
        "collect", "product_analysis", "reference_hero", "image_smoke", "final_suite", "suite", "final_replay",
    )),
}


def run_replay(font):
    with TemporaryDirectory(prefix="tech001-demo-") as folder:
        report = Path(folder) / "report.json"
        command = [sys.executable, "-X", "utf8", "-m", "scripts.final_replay", "--report", str(report)]
        if font:
            command.extend(["--font", str(font)])
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30)
        if result.returncode != 0:
            errors = result.stderr.strip().splitlines()
            last_line = errors[-1] if errors else ""
            if "No module named 'PIL'" in last_line or sys.version_info < (3, 12):
                message = "套图可以直接浏览。复现需要用 README 中配置好的 Python 3.12 虚拟环境重新启动演示。"
            elif "字体" in last_line or "Arial Bold" in last_line or "cannot open resource" in last_line:
                message = "逐字节复现需要样例记录中的 Arial Bold 字体。可以用 --font 指向匹配的字体文件。"
            elif last_line.startswith("ValueError:"):
                message = last_line.removeprefix("ValueError:").strip()
            else:
                message = "复现运行失败。可以按 README 的命令在终端查看详细错误。"
            raise ValueError(message)
        return json.loads(report.read_bytes())


class DemoHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, font=None, replay_lock, **kwargs):
        self.font = font
        self.replay_lock = replay_lock
        super().__init__(*args, **kwargs)

    def send_payload(self, status, content, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def send_json(self, status, **data):
        self.send_payload(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def valid_host(self):
        host = self.headers.get("Host", "")
        return host in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}

    def do_GET(self):
        if not self.valid_host():
            return self.send_error(403)
        path = unquote(urlsplit(self.path).path)
        if path in {"/", "/demo"}:
            self.send_response(302)
            self.send_header("Location", "/demo/")
            self.end_headers()
            return
        name = "demo/index.html" if path == "/demo/" else path.removeprefix("/")
        if name not in PUBLIC_FILES:
            return self.send_error(404)
        try:
            content = (ROOT / name).read_bytes()
        except FileNotFoundError:
            return self.send_error(404)
        suffix = Path(name).suffix
        content_type = {".md": "text/plain", ".py": "text/plain", ".js": "text/javascript"}.get(suffix)
        content_type = content_type or mimetypes.guess_type(name)[0]
        if content_type.startswith("text/") or suffix in {".js", ".json"}:
            content_type += "; charset=utf-8"
        self.send_payload(200, content, content_type)

    do_HEAD = do_GET

    def do_POST(self):
        same_origin = self.headers.get("Origin") == f"http://{self.headers.get('Host')}"
        if not self.valid_host() or not same_origin or self.headers.get("X-TECH001-Demo") != "replay":
            return self.send_json(403, ok=False, message="请从本地演示页面运行复现。")
        if self.path != "/api/replay":
            return self.send_json(404, ok=False, message="此演示操作不存在。")
        if not self.replay_lock.acquire(blocking=False):
            return self.send_json(409, ok=False, message="复现正在运行，请稍等。")
        try:
            report = run_replay(self.font)
        except subprocess.TimeoutExpired:
            self.send_json(504, ok=False, message="复现运行超时，请再试一次。")
        except (OSError, ValueError) as exc:
            self.send_json(422, ok=False, message=str(exc))
        else:
            self.send_json(200, ok=True, report=report)
        finally:
            self.replay_lock.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open", action="store_true", help="open the presentation in the default browser")
    parser.add_argument("--port", type=int, default=0, help="loopback port (default: choose a free one)")
    parser.add_argument("--font", type=Path, help="use the matching font file for byte-for-byte replay")
    args = parser.parse_args()
    handler = partial(DemoHandler, font=args.font.resolve() if args.font else None, replay_lock=Lock())
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        address = f"http://127.0.0.1:{server.server_port}/demo/"
        print(f"TECH-001 演示  {address}", flush=True)
        if args.open:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
