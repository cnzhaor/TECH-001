"""Index reviewable artifacts kept by one local workbench task."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZIP_DEFLATED

from .collect import sha
from .card_generation import NAMES

ANALYSIS_FILES = {
    "input.json": "分析输入", "source-sheet.jpg": "实拍拼图", "vision-run.json": "视觉模型请求与回复",
    "candidates.json": "候选事实与来源", "review.json": "采用的事实与参考规则",
    "planner-run.json": "分镜模型请求与回复", "storyboard-review.json": "分镜修改记录",
    "storyboard.json": "俄语文案与分镜",
}


def log_action(state, action, status):
    state.setdefault("history", []).append({
        "action": action, "status": status, "at": datetime.now(timezone.utc).isoformat(),
        "phase": state["phase"], "message": state.get("message", ""),
    })


def artifacts(d, *, include_suites=True):
    root = d.resolve()
    records = {}

    def add(file, group, title, *, ai=False):
        if not file.is_file() or not file.resolve().is_relative_to(root):
            return
        modified = file.stat().st_mtime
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
        for result in sorted(folder.glob("*/result.json")):
            role, _, attempt = result.parent.name.rpartition("-")
            if role in NAMES and attempt.isdecimal():
                add(result, group, f"{NAMES[role]} · 第 {int(attempt) + 1} 次请求与结果", ai=True)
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
    records = artifacts(d, include_suites=False)

    def write(file, group, title):
        if not file.resolve().is_relative_to(root):
            raise ValueError("留痕文件超出当前任务目录。")
        name = "trace/" + file.absolute().relative_to(d.absolute()).as_posix()
        archive.write(file, name, compress_type=ZIP_DEFLATED)
        entries.append({"file": name, "group": group, "title": title})

    for file, row in records.values():
        write(file, row["group"], row["title"])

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
    document("index.json", {"task": d.name, "offerId": state["offer"], "skuId": state["sku"],
                            "suiteVersion": version, "currentBatch": state.get("cardBatch"),
                            "timeline": "trace/timeline.json", "records": entries})
