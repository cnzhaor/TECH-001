"""Browser controls for generating and reviewing the submitted SKU on this computer."""
import argparse
import json
import mimetypes
import os
import re
import shutil
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

from .collect import save_json, sha
from .final_suite import render_run
from .hero import DEFAULT_FACTS, reference
from .nerv import api_base_url, read_env
from .reference_hero import PILOT, generate_reference
from . import studio_flow as flow, studio_trace

ROOT = Path(__file__).resolve().parents[1]
JOBS = Path(".local/runs/studio")
PORT = 18763
HOST = f"127.0.0.1:{PORT}"
CARDS = ("01-hero.png", "02-detail.png", "03-dimensions.png", "04-dishes.png")
SKU_PHOTO = "0ed6d77a51da9abfe9672931206859903c95ce702342f00ac7db47dbaf9d76ae.jpeg"
lock = threading.Lock()
active = None


WORKFLOW_HTML = (ROOT / "demo/workflow.html").read_bytes()
WORKFLOW_JS = (ROOT / "demo/workflow.js").read_bytes()
BUILD_SOURCES = (*flow.RENDER_SOURCES, ROOT / "scripts/studio.py", ROOT / "scripts/studio_trace.py", ROOT / "demo/workflow.html",
                 ROOT / "demo/workflow.js", ROOT / "scripts/ozon_library.py", flow.ozon_library.CATALOG)


def workbench_build():
    return sha("\n".join(sha(path.read_bytes()) for path in BUILD_SOURCES).encode("ascii"))


BUILD = workbench_build()


def read(path):
    return json.loads(path.read_bytes())


def current():
    pointer = JOBS / "current.json"
    return read(pointer)["id"] if pointer.exists() else ""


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


def state():
    job = current()
    status = read(JOBS / job / "status.json") if job else {"phase": "ready"}
    if status["phase"] == "busy" and active != job:
        status = {"phase": "interrupted", "message": "上次操作中断，可继续这次任务。"}
    return dict(status, id=job, configured=configuration()["image"])


def prepare(path):
    shutil.copytree(PILOT, path / "analysis")
    shutil.copyfile(DEFAULT_FACTS, path / "facts.json")


def candidate(path):
    generation = path / "reference-generation"
    result = read(generation / "result.json")
    if result["state"] != "delivered" or result["file"] not in ("hero-base.png", "hero-base.jpeg", "hero-base.webp"):
        raise ValueError("底图尚未成功返回。")
    base = generation / result["file"]
    if sha(base.read_bytes()) != result["sha256"]:
        raise ValueError("底图文件校验失败。")
    return base, result["sha256"]


def perform(path, mode, action, digest):
    generation = path / "reference-generation"
    if mode == "sample":
        render_run(PILOT.parent, path / "suite-final", facts_path=path / "facts.json")
    elif action == "approve":
        _, actual = candidate(path)
        if digest != actual:
            raise ValueError("待审核底图已变化，请刷新后重新核对。")
        ref, _ = reference(read(path / "facts.json"))
        save_json(generation / "review.json", {
            "acceptedBaseSha256": actual, "referenceSha256": ref["sha256"],
            "storyboardSha256": sha((path / "analysis/storyboard.json").read_bytes()),
            "method": "操作者在工作台并列对照 SKU 实拍后确认采用。",
            "observations": ["已核对颜色、印花比例、布边和额外物件。"],
        })
        render_run(path, path / "suite-final", facts_path=path / "facts.json")
    else:
        if not generate_reference(path / "analysis", generation, path / "facts.json"):
            status = read(generation / "result.json")["state"]
            if status in {"prepared", "awaiting_original_result", "lookup_error", "unconfirmed"}:
                return {"phase": "pending", "message": "接口尚未交付。点击查询可找回同一次请求。"}
            raise ValueError("生图接口未交付可用底图（" + status + "）。请检查授权或额度。")
        _, actual = candidate(path)
        return {"phase": "review", "digest": actual}
    return {"phase": "done", "mode": mode}


def worker(path, mode, action, digest):
    global active
    try:
        result = perform(path, mode, action, digest)
    except Exception as exc:
        # A render failure after review should let the operator retry with the same image.
        result = {"phase": "error", "message": "操作失败，请检查本地素材、网络和接口配置。"}
        if isinstance(exc, ValueError) and str(exc):
            result["message"] = str(exc)[:240]
        if mode == "online" and action == "approve":
            result.update(phase="review", digest=digest)
    with lock:
        try:
            save_json(path / "status.json", result)
        finally:
            active = None


def start(action, expected, digest):
    global active
    with lock:
        now = state()
        if active or expected != now["id"]:
            raise ValueError("任务状态已变化，请刷新页面。")
        fresh = action in {"sample", "online"}
        if fresh:
            if now["phase"] in {"pending", "interrupted"} and action == "online":
                raise ValueError("请先继续原任务，确认上次生图结果。")
            if action == "online" and not now["configured"]:
                raise ValueError("请先在本机 .env 中配置 IMAGE_BASE_URL、IMAGE_API_KEY 和 IMAGE_MODEL。")
            path = JOBS / uuid.uuid4().hex
            prepare(path)
            mode = action
            save_json(path / "job.json", {"mode": mode})
        else:
            if not expected or not ((action == "approve" and now["phase"] == "review" and digest == now.get("digest"))
                                    or (action == "resume" and now["phase"] in {"pending", "interrupted"})):
                raise ValueError("当前步骤不能执行此操作。")
            path = JOBS / expected
            mode = read(path / "job.json")["mode"]
        save_json(path / "status.json", {"phase": "busy"})
        if fresh:
            save_json(JOBS / "current.json", {"id": path.name})
        active = path.name
        threading.Thread(target=worker, args=(path, mode, action, digest), daemon=True).start()
        return state()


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
        if route == "/state":
            with lock:
                snapshot = state()
            return self.send(200, json.dumps(snapshot).encode())
        if route in ("/", "/quick"):
            html = WORKFLOW_HTML.replace(b"__BUILD__", BUILD.encode("ascii"))
            return self.send(200, html, "text/html; charset=utf-8")
        if route == "/workflow.js":
            return self.send(200, WORKFLOW_JS, "text/javascript; charset=utf-8")
        files = {"/studio.js": Path("demo/studio.js"),
                 "/style.css": Path("demo/style.css"), "/sku.jpeg": Path("samples/1688/images") / SKU_PHOTO}
        path = files.get(route)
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
                            "message": "当前套图无法导出。请检查原任务已审核的底图和素材。",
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
                elif name == "base" and status["phase"] in ("review", "done"):
                    path = flow.base(d, status)
                elif name == "sku" or re.fullmatch(r"detail-\d+", name):
                    field = status["skuField"] if name == "sku" else f"detailImages[{int(name[7:])}]"
                    path = Path(flow.assets(status)[field]["file"])
            except (ValueError, KeyError, OSError):
                return self.send_error(404)
        match = re.fullmatch(r"/results/([0-9a-f]{32})/([a-z0-9.\-]+)", route)
        if match:
            job = JOBS / match[1]
            if match[2] in CARDS and (job / "suite-final/suite-manifest.json").is_file():
                path = job / "suite-final" / match[2]
            elif match[2] == "base" and (job / "reference-generation/result.json").is_file():
                try:
                    path, _ = candidate(job)
                except (ValueError, OSError):
                    pass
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
            elif self.path == "/action":
                body = json.loads(raw)
                if body.get("action") == "online":
                    return self.send(409, json.dumps({"message": "工作台已升级为逐图生成，请刷新页面。"}).encode())
                result = start(body["action"], body["id"], body.get("digest"))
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
