"""Index reviewable artifacts kept by one local workbench task."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED

from .collect import sha
from .card_generation import NAMES

TRACE_VERSION = 2
RESULT_IMAGE = re.compile(r"[a-z0-9_-]+\.(?:png|jpe?g|webp)", re.I)

ANALYSIS_FILES = {
    "input.json": "分析输入", "source-sheet.jpg": "实拍拼图", "vision-run.json": "视觉模型请求与回复",
    "candidates.json": "候选事实与来源", "evidence-check.json": "事实来源校验",
    "review.json": "采用的事实与参考规则",
    "planner-run.json": "分镜模型请求与回复", "storyboard-review.json": "分镜修改记录",
    "storyboard.json": "俄语文案与分镜",
}


def log_action(state, action, status, **details):
    context = {"operationId": state["operationId"]} if state.get("operationId") else {}
    if state.get("cardBatch"):
        context["batch"] = state["cardBatch"]
    if card := details.get("card"):
        context["attempt"] = state.get("cardAttempts", {}).get(card, 0) + 1
    state.setdefault("history", []).append({
        "action": action, "status": status, "at": datetime.now(timezone.utc).isoformat(),
        "phase": state["phase"], "message": state.get("message", ""), **context, **details,
    })


def artifacts(d, *, include_suites=True):
    root = d.resolve()
    records = {}

    def add(file, group, title, *, ai=False):
        try:
            if not file.is_file() or not file.resolve().is_relative_to(root):
                return
            modified = file.stat().st_mtime
        except OSError:
            return
        token = sha(file.relative_to(d).as_posix().encode())
        records[token] = (file, {"file": "record-" + token, "group": group, "title": title,
                                "format": file.suffix[1:], "updated": modified, "ai": ai})

    add(d / "export.json", "商品与实拍", "采集插件原始导出")
    add(d / "selection.json", "商品与实拍", "选入分析的详情图编号")
    for file in (d / "photo-selection").glob("*/*.json"):
        if re.fullmatch(r"page-\d+|final", file.stem):
            add(file, "商品与实拍", "AI 选图 · " + file.stem, ai=True)
    for folder in [d / "analysis", *sorted(d.glob("analysis-*"))]:
        group = "事实与分镜" if folder.name == "analysis" else "历史分析 · " + folder.name[-8:]
        for name, title in ANALYSIS_FILES.items():
            add(folder / name, group, title, ai=name in {"vision-run.json", "planner-run.json"})
        for file in folder.glob("reference-selection-*.json"):
            add(file, group, "Ozon 参考选取记录", ai=True)
        for file in folder.glob("brief-translation-*.json"):
            add(file, group, "英文构图翻译记录", ai=True)
    for file in d.glob("planner-*.json"):
        add(file, "历史分镜", "分镜模型请求与回复", ai=True)
    for folder in sorted((d / "card-generations").glob("*")):
        group = "逐图生成 · " + folder.name[:8]
        add(folder / "requests.json", group, "本批次逐图请求")
        add(folder / "storyboard.json", group, "本批次分镜")
        add(folder / "facts.json", group, "本批次已审核事实")
        add(folder / "material-checks.json", group, "图位选材校验")
        for attempt in sorted(folder.glob("*-*")):
            role, _, number = attempt.name.rpartition("-")
            if role not in NAMES or not number.isdecimal():
                continue
            title = f"{NAMES[role]} · 第 {int(number) + 1} 次"
            add(attempt / "attempt.json", group, title + " · 输入与裁切")
            add(attempt / "visual-review.json", group, title + " · 人工复核")
            add(attempt / "vision-review.json", group, title + " · AI 复核提示", ai=True)
            add(attempt / "background/result.json", group, title + " · AI 背景请求与结果", ai=True)
            add(attempt / "generation-error.json", group, title + " · 请求异常", ai=True)
            add(attempt / "dimension-anchors.json", group, title + " · 尺寸线端点")
            for location in sorted(attempt.glob("dimension-location-*.json")):
                add(location, group, title + " · 尺寸端点定位记录", ai=True)
            result = attempt / "result.json"
            try:
                composed = json.loads(result.read_bytes()).get("visualSource") in {"photo", "diagram", "spec"}
            except (OSError, ValueError, AttributeError):
                continue
            add(result, group, title + (" · 本地合成结果" if composed else " · AI 生图请求与结果"), ai=not composed)
    if not include_suites:
        return records
    for folder in sorted((d / "suites").glob("*")):
        if not re.fullmatch("[0-9a-f]{64}", folder.name):
            continue
        group = "成图版本 · " + folder.name[:8]
        for name, title in (("overview.png", "查看套图总览"), ("suite.zip", "下载这版套图"),
                            ("suite-manifest.json", "逐图来源与文件校验"), ("storyboard.json", "本版分镜")):
            add(folder / name, group, title)
    return records

def archive_trace(archive, d, state, version):
    """Snapshot the saved task evidence alongside this version's rendered cards."""
    root = d.resolve()
    entries = []
    written = set()
    records = artifacts(d, include_suites=False)

    def write(file, group, title, *, ai=False):
        if not file.resolve().is_relative_to(root):
            raise ValueError("留痕文件超出当前任务目录。")
        name = "trace/" + file.absolute().relative_to(d.absolute()).as_posix()
        if name in written:
            return
        archive.write(file, name, compress_type=ZIP_DEFLATED)
        written.add(name)
        entries.append({"file": name, "group": group, "title": title, "ai": ai})

    for file, row in records.values():
        write(file, row["group"], row["title"], ai=row["ai"])
        if file.name != "result.json" or not file.is_relative_to(d / "card-generations"):
            continue
        result = json.loads(file.read_bytes())
        image = result.get("file", "")
        if image and RESULT_IMAGE.fullmatch(image):
            path = file.with_name(image)
            if path.is_file():
                write(path, row["group"], "生成结果底图", ai=row["ai"])
        if result.get("visualSource") in {"photo", "diagram", "spec"}:
            for name, label in (("preview.png", "人工审核预览"), ("annotated.png", "带标注底图")):
                path = file.with_name(name)
                if path.is_file():
                    write(path, row["group"], label)

    for board in sorted((d / "suites").glob("*/storyboard.json")):
        if re.fullmatch("[0-9a-f]{64}", board.parent.name) and board.parent.name != version:
            write(board, "历史分镜", "上一版已审核分镜")

    if state.get("manifest"):
        manifest = Path(state["manifest"])
        if manifest.name != "manifest.json" or not manifest.resolve().is_relative_to((root / "collected")):
            raise ValueError("采集素材清单路径无效。")
        write(manifest, "商品与实拍", "采集素材清单")
        product = manifest.with_name("product.json")
        if product.is_file():
            write(product, "商品与实拍", "SKU 快照")
        image_files = {row["file"] for row in json.loads(manifest.read_bytes())["assets"]
                       if row["status"] == "ready"}
        for name in sorted(image_files):
            image = manifest.parent / name
            if not image.resolve().is_relative_to((manifest.parent / "images").resolve()):
                raise ValueError("采集图片路径无效。")
            write(image, "商品与实拍", "采集实拍")
    if not state.get("cardBatch"):
        folder = d / state.get("generationDir", "reference-generation")
        for name in ("result.json", "review.json"):
            if (folder / name).is_file():
                write(folder / name, "历史底图生成", name)

    def document(name, value):
        archive.writestr("trace/" + name, json.dumps(value, ensure_ascii=False, indent=2) + "\n",
                         compress_type=ZIP_DEFLATED)

    document("timeline.json", state.get("history", []))
    document("index.json", {"schemaVersion": TRACE_VERSION, "task": d.name,
                            "offerId": state["offer"], "skuId": state["sku"],
                            "suiteVersion": version, "currentBatch": state.get("cardBatch"),
                            "timeline": "trace/timeline.json", "records": entries})
