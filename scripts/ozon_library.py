"""Select design methods from the assessed Ozon galleries for this SKU."""
import json
import uuid
from pathlib import Path

from . import product_analysis as analysis

CATALOG = Path(__file__).resolve().parents[1] / "evidence/ozon-library.json"


def select(out, facts, *, photos=None):
    catalog = json.loads(CATALOG.read_bytes())
    candidates = {}
    notes = []
    for product in catalog:
        notes.append(product["name"] + " · " + product["summary"])
        for image in product["images"]:
            key = f'{product["id"]}/{image["number"]}'
            candidates[key] = (product, image)
            notes.append(key + " " + ",".join(image.get("layouts", ["top"])) + " " + image["observation"])
    prompt = """从以下题包图库为当前 SKU 的六张俄语商品图各选一张参考图。
按已核准的事实、可用的实拍字段和图位任务选择，允许跨品类。仅借鉴设计方法。
返回 JSON 对象，键为 product,detail,selling_point,function,dimensions,scene。
每项包含 ref（库中精确的 商品编号/图号 字符串）、reason（与本 SKU 及图位的关联）、
rule（可直接用于分镜的中文设计规则，包括本次商品的取景、文案层级与实拍选择）、
tone（light 或 dark）。每段不超过 400 字。六个图位平级，每张独立构图，六张配色协调，卖点、动作和环境分工清楚。
尺寸图使用可核对的本体规格与测量部位。缺少几何尺寸时，此位置展示可核对的外观、细节或用途。商品全貌图完整展示当前 SKU，结构、图案和颜色按现有实拍，件数仅按核准事实表达。
已核准的商品事实：""" + json.dumps(facts, ensure_ascii=False) + "\n图库：\n" + "\n".join(notes)
    # Keep invalid or interrupted attempts inspectable without reusing their answer.
    layouts = {}
    if photos is not None:
        roles = analysis.listing_roles(facts)
        for role, keys in roles.items():
            available = {field for key in keys & facts.keys() for field in facts[key]["sources"] if field in photos
                         and min(photos[field].get("width", 160), photos[field].get("height", 160)) >= 160}
            eligible = {"top"}
            if role in {"product", "selling_point"}:
                eligible.add("side")
            if available:
                extra = {"detail": "callout", "function": "action", "scene": "environment"}.get(role)
                if extra:
                    eligible.add(extra)
            if role == "dimensions" and "product_dimensions" in keys:
                eligible.add("measurement")
            layouts[role] = {ref: sorted(eligible & set(image.get("layouts", ["top"])))
                             for ref, (_, image) in candidates.items()
                             if eligible & set(image.get("layouts", ["top"]))}
        prompt += ("\n优先同类或结构接近的参考。为每个图位另返回 layout，必须是该参考和该图位共同支持的版式。"
                   "top 为顶部标题，side 为左文右图，callout 为特写引线，action 为动作实拍，"
                   "environment 为环境画面，measurement 为尺寸标注。详情素材仅供建议，同款和可见性由操作者确认。"
                   "\n每个图位可选参考编号与版式：" + json.dumps(layouts, ensure_ascii=False))
    answer = analysis.ask(prompt, None, out / f"reference-selection-{uuid.uuid4().hex}.json")
    if not isinstance(answer, dict) or set(answer) != set(analysis.SIX_ROLES):
        raise ValueError("参考图选择不完整，请重新选择。")
    result = {"library": "ozon-task-10", "selections": {}, "rules": {}, "photoLayouts": {}}
    if photos is not None:
        result["layoutStyles"] = {}
    for role, row in answer.items():
        if (not isinstance(row, dict) or not isinstance(row.get("ref"), str) or row["ref"] not in candidates
                or any(not isinstance(row.get(k), str) or not 0 < len(row[k].strip()) <= 1000 for k in ("reason", "rule"))
                or row.get("tone") not in ("light", "dark")):
            raise ValueError("参考图编号或设计规则无效，请重新选择。")
        product, image = candidates[row["ref"]]
        result["selections"][role] = {k: v for k, v in product.items() if k != "images"} | image | {"reason": row["reason"]}
        result["rules"][role] = row["rule"]
        if role not in ("product", "dimensions"):
            result["photoLayouts"][role] = answer["product"]["tone"] if photos is not None else row["tone"]
        if photos is not None:
            choices = layouts[role].get(row["ref"], [])
            selected = row.get("layout")
            if selected not in choices:
                selected = next((style for style in choices if style != "top"), "top")
                result["selections"][role]["layoutNote"] = "参考版式与当前图位条件不完全匹配，已采用可用版式。"
            result["layoutStyles"][role] = selected
    if photos is not None:
        result["tone"] = answer["product"]["tone"]
    return result
