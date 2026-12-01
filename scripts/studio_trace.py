"""Index reviewable artifacts kept by one local workbench task."""
import re
from datetime import datetime, timezone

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


def artifacts(d):
    root = d.resolve()
    records = {}

    def add(file, group, title):
        if not file.is_file() or not file.resolve().is_relative_to(root):
            return
        modified = file.stat().st_mtime
        token = sha(file.relative_to(d).as_posix().encode())
        records[token] = (file, {"file": "record-" + token, "group": group, "title": title,
                                "format": file.suffix[1:], "updated": modified})

    add(d / "export.json", "商品与实拍", "采集插件原始导出")
    add(d / "selection.json", "商品与实拍", "选入分析的详情图编号")
    for file in (d / "photo-selection").glob("*/*.json"):
        if re.fullmatch(r"page-\d+|final", file.stem):
            add(file, "商品与实拍", "AI 选图 · " + file.stem)
    for folder in [d / "analysis", *sorted(d.glob("analysis-*"))]:
        group = "事实与分镜" if folder.name == "analysis" else "历史分析 · " + folder.name[-8:]
        for name, title in ANALYSIS_FILES.items():
            add(folder / name, group, title)
        for file in folder.glob("reference-selection-*.json"):
            add(file, group, "Ozon 参考选取记录")
    for file in d.glob("planner-*.json"):
        add(file, "历史分镜", "分镜模型请求与回复")
    for folder in sorted((d / "card-generations").glob("*")):
        group = "逐图生成 · " + folder.name[:8]
        add(folder / "requests.json", group, "本批次逐图请求")
        for result in sorted(folder.glob("*/result.json")):
            role, _, attempt = result.parent.name.rpartition("-")
            if role in NAMES and attempt.isdecimal():
                add(result, group, f"{NAMES[role]} · 第 {int(attempt) + 1} 次请求与结果")
    for folder in sorted((d / "suites").glob("*")):
        if not re.fullmatch("[0-9a-f]{64}", folder.name):
            continue
        group = "成图版本 · " + folder.name[:8]
        for name, title in (("overview.png", "查看套图总览"), ("suite.zip", "下载这版套图"),
                            ("suite-manifest.json", "逐图来源与文件校验"), ("storyboard.json", "本版分镜")):
            add(folder / name, group, title)
    return records
