"""Serve the local SKU generation and review workbench."""
import argparse
import errno
import json
import mimetypes
import os
import re
import webbrowser
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .collect import sha
from .nerv import api_base_url, read_env
from . import studio_flow as flow, studio_trace

ROOT = Path(__file__).resolve().parents[1]
PORT = 18763
LAUNCH_PORTS = range(PORT, PORT + 5)
WORKFLOW_HTML = (ROOT / "workbench/workflow.html").read_bytes()
WORKFLOW_JS = (ROOT / "workbench/workflow.js").read_bytes()
COMPOSITION_JS = (ROOT / "workbench/composition.js").read_bytes()
BUILD_SOURCES = (*flow.RENDER_SOURCES, ROOT / "scripts/studio.py", ROOT / "workbench/style.css", ROOT / "workbench/workflow.html",
                 ROOT / "workbench/workflow.js", ROOT / "workbench/composition.js", flow.SAMPLE_CATALOG,
                 ROOT / "scripts/ozon_library.py", flow.ozon_library.CATALOG)


def workbench_build():
    return sha("\n".join(sha(path.read_bytes()) for path in BUILD_SOURCES).encode("ascii"))


BUILD = workbench_build()
INSTANCE = {"build": BUILD, "project": sha(os.fsencode(ROOT))}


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


class StudioServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False


class Handler(BaseHTTPRequestHandler):
    @property
    def host(self):
        return f"127.0.0.1:{self.server.server_port}"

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
        if self.headers.get("Host") != self.host:
            return self.send_error(403)
        url = urlsplit(self.path)
        route = url.path
        if route == "/version":
            return self.send(200, json.dumps(INSTANCE).encode())
        if route == "/configuration":
            return self.send(200, json.dumps(configuration()).encode())
        if route == "/sample-products":
            rows = [{"id": row["id"], "label": row["label"]} for row in flow.sample_products()]
            return self.send(200, json.dumps(rows).encode())
        if route == "/":
            html = WORKFLOW_HTML.replace(b"__BUILD__", BUILD.encode("ascii"))
            return self.send(200, html, "text/html; charset=utf-8")
        if route == "/workflow.js":
            return self.send(200, WORKFLOW_JS, "text/javascript; charset=utf-8")
        if route == "/composition.js":
            return self.send(200, COMPOSITION_JS, "text/javascript; charset=utf-8")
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
                if name in flow.ARTIFACT_FILES:
                    versions = parse_qs(url.query, keep_blank_values=True).get("version")
                    if versions is not None:
                        if len(versions) != 1:
                            return self.send_error(400)
                        folder = flow.suite_by_version(d, versions[0])
                        file = folder / name
                        if not file.is_file() or not file.resolve().is_relative_to(folder.resolve()):
                            return self.send_error(404)
                        return self.send(200, file.read_bytes(), mimetypes.guess_type(file.name)[0] or "application/octet-stream")
                if name == "trace" or name.startswith("record-"):
                    live_trace = name == "trace" and url.query == "live=1"
                    if live_trace:
                        history = flow.read(d / "flow.json").get("history", [])
                    records = studio_trace.artifacts(d)
                    if name == "trace":
                        rows = [row for _, row in records.values()]
                        return self.send(200, json.dumps({"history": history, "rows": rows} if live_trace else rows).encode())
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
                        status["suiteCards"] = [{"file": card["file"], "role": card["role"], "purpose": card.get("purpose")}
                                                for card in manifest["cards"]]
                if name == "state":
                    return self.send(200, json.dumps(status).encode())
                if name == "sheet":
                    path = d / "analysis/source-sheet.jpg"
                elif match := re.fullmatch(r"preview-([a-z_]+)", name):
                    path = flow.preview_file(d, status, match[1])
                elif match := re.fullmatch(r"preview-source-([a-z_]+)", name):
                    return self.send(200, flow.preview_source(d, status, match[1]), "image/png")
                elif name == "sku" or re.fullmatch(r"detail-\d+", name):
                    field = status["skuField"] if name == "sku" else f"detailImages[{int(name[7:])}]"
                    path = Path(flow.assets(status)[field]["file"])
            except (ValueError, KeyError, OSError):
                return self.send_error(404)
        if path is None or not path.is_file():
            return self.send_error(404)
        self.send(200, path.read_bytes(), mimetypes.guess_type(str(path))[0] or "application/octet-stream")

    def do_POST(self):
        if (self.headers.get("Host") != self.host or self.headers.get("Origin") != "http://" + self.host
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
                result = flow.create_sample(json.loads(raw)["sample"])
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


def current_instance(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", "/version")
        response = connection.getresponse()
        return response.status == 200 and json.loads(response.read(1024)) == INSTANCE
    except (OSError, HTTPException, ValueError, RecursionError):
        return False
    finally:
        connection.close()


def open_instance(port):
    url = f"http://127.0.0.1:{port}/"
    print(f"正在使用已启动的工作台：{url}", flush=True)
    webbrowser.open(url)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)
    ports = LAUNCH_PORTS if args.open else (PORT,)
    if args.open:
        # A fallback may still be running after the preferred port becomes free.
        for port in ports:
            if current_instance(port):
                open_instance(port)
                return
    for port in ports:
        try:
            server = StudioServer(("127.0.0.1", port), Handler)
        except OSError as exc:
            occupied = exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10013
            if not args.open or not occupied:
                raise
            # Another double-click may have started the server since the probe.
            if current_instance(port):
                open_instance(port)
                return
            continue
        with server:
            url = f"http://127.0.0.1:{port}/"
            print(f"工作台已启动：{url}  使用期间请保持此窗口打开。", flush=True)
            if args.open:
                webbrowser.open(url)
            server.serve_forever()
        return
    parser.exit(1, f"本机端口 {ports[0]} 至 {ports[-1]} 均被占用。请释放其中一个端口后重新打开工作台。\n")


if __name__ == "__main__":
    main()
