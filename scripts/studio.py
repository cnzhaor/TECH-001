"""Serve the local SKU generation and review workbench."""
import argparse
import json
import mimetypes
import os
import re
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from .collect import sha
from .nerv import api_base_url, read_env
from . import studio_flow as flow, studio_trace

ROOT = Path(__file__).resolve().parents[1]
PORT = 18763
HOST = f"127.0.0.1:{PORT}"
WORKFLOW_HTML = (ROOT / "workbench/workflow.html").read_bytes()
WORKFLOW_JS = (ROOT / "workbench/workflow.js").read_bytes()
BUILD_SOURCES = (*flow.RENDER_SOURCES, ROOT / "scripts/studio.py", ROOT / "workbench/style.css", ROOT / "workbench/workflow.html",
                 ROOT / "workbench/workflow.js", ROOT / "scripts/ozon_library.py", flow.ozon_library.CATALOG)


def workbench_build():
    return sha("\n".join(sha(path.read_bytes()) for path in BUILD_SOURCES).encode("ascii"))


BUILD = workbench_build()


def configuration():
    config = read_env()
    result = {}
    for kind, prefix, model_field in (("reason", "REASONING", "model"), ("image", "IMAGE", "imageModel")):
        try:
            base = api_base_url(config.get(prefix + "_BASE_URL", ""))
        except ValueError:
            base = ""
        model = config.get(prefix + "_MODEL", "")
        has_key = bool(config.get(prefix + "_API_KEY"))
        result[kind + "BaseUrl"] = base
        result[model_field] = model
        result[kind + "KeyConfigured"] = has_key
        result[kind] = bool(base and model and has_key)
    return result


class Handler(BaseHTTPRequestHandler):
    def send(self, code, data, mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def current_backend(self):
        if workbench_build() == BUILD:
            return True
        self.send(409, json.dumps({
            "message": "工作台代码已更新。请重新启动工作台，再打开当前任务。",
        }).encode())
        return False

    def current_workflow_page(self):
        if not self.current_backend():
            return False
        if self.headers.get("X-Workbench-Build") == BUILD:
            return True
        self.send(409, json.dumps({
            "message": "工作台已更新。请刷新当前页面后继续，已保存的任务会保留。",
        }).encode())
        return False

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.send_error(403)
        route = urlsplit(self.path).path
        if route == "/version":
            return self.send(200, json.dumps({"build": BUILD}).encode())
        if route == "/configuration":
            return self.send(200, json.dumps(configuration()).encode())
        if route == "/":
            html = WORKFLOW_HTML.replace(b"__BUILD__", BUILD.encode("ascii"))
            return self.send(200, html, "text/html; charset=utf-8")
        if route == "/workflow.js":
            return self.send(200, WORKFLOW_JS, "text/javascript; charset=utf-8")
        path = ROOT / "workbench/style.css" if route == "/style.css" else None
        preview = re.fullmatch(r"/ozon-previews/(\d+-\d+\.jpg)", route)
        if preview:
            path = ROOT / "evidence/ozon-previews" / preview[1]
        if route == "/ozon-library":
            path = flow.ozon_library.CATALOG
        full = re.fullmatch(r"/flow/([0-9a-f]{32})/([\w.\-]+)", route)
        if full:
            name = full[2]
            if name in ("trace", "state") and not self.current_workflow_page():
                return
            try:
                d = flow.job(full[1])
                if name == "trace" or name.startswith("record-"):
                    records = studio_trace.artifacts(d)
                    if name == "trace":
                        return self.send(200, json.dumps([row for _, row in records.values()]).encode())
                    item = records.get(name.removeprefix("record-"))
                    if item is None:
                        return self.send_error(404)
                    file = item[0]
                    mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                    return self.send(200, file.read_bytes(), mime)
                status = flow.snapshot(d)
                if status["phase"] == "done" and (name == "state" or name in flow.ARTIFACT_FILES):
                    if name != "state" and not self.current_backend():
                        return
                    try:
                        suite = flow.ensure_suite(d, status)
                    except (ValueError, KeyError, OSError):
                        return self.send(422, json.dumps({
                            "message": "当前套图无法导出。请检查分镜、素材和已保存的成图记录。",
                        }).encode())
                    if name != "state":
                        path = suite / name
                    else:
                        status["suiteVersion"] = suite.name
                        manifest = flow.read(suite / "suite-manifest.json")
                        status["suiteCards"] = [{"file": card["file"], "role": card["role"]}
                                                for card in manifest["cards"]]
                if name == "state":
                    return self.send(200, json.dumps(status).encode())
                if name == "sheet":
                    path = d / "analysis/source-sheet.jpg"
                elif name == "sku" or re.fullmatch(r"detail-\d+", name):
                    field = status["skuField"] if name == "sku" else f"detailImages[{int(name[7:])}]"
                    path = Path(flow.assets(status)[field]["file"])
            except (ValueError, KeyError, OSError):
                return self.send_error(404)
        if path is None or not path.is_file():
            return self.send_error(404)
        self.send(200, path.read_bytes(), mimetypes.guess_type(str(path))[0] or "application/octet-stream")

    def do_POST(self):
        if (self.headers.get("Host") != HOST or self.headers.get("Origin") != "http://" + HOST
                or self.headers.get_content_type() != "application/json"):
            return self.send_error(403)
        if self.path in ("/import", "/import-sample", "/flow-action") and not self.current_workflow_page():
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= (4*1024*1024 if self.path == "/import" else 65536):
                raise ValueError("请求大小无效。")
            raw = self.rfile.read(size)
            if self.path == "/import":
                result = flow.create(raw)
            elif self.path == "/import-sample":
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError("请求无效，请重新选择示例商品。")
                result = flow.create_sample(body.get("sample", "dishcloth"))
            elif self.path == "/configuration":
                body = json.loads(raw)
                if not isinstance(body, dict):
                    raise ValueError("模型连接设置格式无效。")
                updates = {}
                for field, setting in (("reasonBaseUrl", "REASONING_BASE_URL"), ("imageBaseUrl", "IMAGE_BASE_URL"),
                                       ("reasonKey", "REASONING_API_KEY"), ("imageKey", "IMAGE_API_KEY"),
                                       ("model", "REASONING_MODEL"), ("imageModel", "IMAGE_MODEL")):
                    value = body.get(field, "")
                    if not isinstance(value, str) or not re.fullmatch(r"[^\x00-\x1f\x7f]{0,512}", value):
                        raise ValueError("配置包含无效字符。")
                    if value:
                        updates[setting] = api_base_url(value.strip()) if setting.endswith("_BASE_URL") else value
                os.environ.update(updates)
                result = {"saved": True}
            elif self.path == "/flow-action":
                body = json.loads(raw)
                result = flow.step(flow.job(body["id"]), body["action"], body)
            else:
                return self.send_error(404)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            return self.send(400, json.dumps({"message": str(exc)[:240]}).encode())
        self.send(202, json.dumps(result).encode())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        if not args.open:
            raise
        try:
            with urlopen("http://" + HOST + "/version", timeout=2) as response:
                matches = json.load(response) == {"build": BUILD}
        except (URLError, TimeoutError, ValueError):
            matches = False
        if not matches:
            parser.exit(1, f"端口 {PORT} 上的工作台版本与当前文件不同，或端口被占用。"
                           "请关闭之前的启动窗口，然后重新打开工作台。\n")
        webbrowser.open("http://" + HOST)
        return
    if args.open:
        webbrowser.open("http://" + HOST)
    with server:
        server.serve_forever()


if __name__ == "__main__":
    main()
