"""Select design methods from the assessed Ozon galleries for this SKU."""
import json
import uuid
from pathlib import Path

from . import product_analysis as analysis

CATALOG = Path(__file__).resolve().parents[1] / "evidence/ozon-library.json"


def select(out, facts):
    catalog = json.loads(CATALOG.read_bytes())
    candidates = {}
    notes = []
    for product in catalog:
        notes.append(product["name"] + " · " + product["summary"])
        for image in product["images"]:
            key = f'{product["id"]}/{image["number"]}'
            candidates[key] = (product, image)
            notes.append(key + " " + image["observation"])
    prompt = """从以下题包图库为当前 SKU 的六张俄语商品图各选一张参考图。
按已核准的事实、可用的实拍字段和图位任务选择，允许跨品类。仅借鉴设计方法。
返回 JSON 对象，键为 product,detail,selling_point,function,dimensions,scene。
每项包含 ref（库中精确的 商品编号/图号 字符串）、reason（与本 SKU 及图位的关联）、
rule（可直接用于分镜的中文设计规则，包括本次商品的取景、文案层级与实拍选择）、
tone（light 或 dark）。每段不超过 400 字。六个图位平级，每张独立构图，六张配色协调，卖点、动作和环境分工清楚。
尺寸图独立选用能看清测量部位的同款实拍，缺少合适照片时用独立尺寸示意图；数值限已核实的本体规格。商品全貌图完整展示实物，结构或图案与本款一致。有对应实拍时，织物优先借鉴叠放陈列和柔和厨房台面构图，件数仅按已核准事实表达。
已核准的商品事实：""" + json.dumps(facts, ensure_ascii=False) + "\n图库：\n" + "\n".join(notes)
    # Keep invalid or interrupted attempts inspectable without reusing their answer.
    answer = analysis.ask(prompt, None, out / f"reference-selection-{uuid.uuid4().hex}.json")
    if not isinstance(answer, dict) or set(answer) != set(analysis.SIX_ROLES):
        raise ValueError("参考图选择不完整，请重新选择。")
    result = {"library": "ozon-task-10", "selections": {}, "rules": {}, "photoLayouts": {}}
    for role, row in answer.items():
        if (not isinstance(row, dict) or not isinstance(row.get("ref"), str) or row["ref"] not in candidates
                or any(not isinstance(row.get(k), str) or not 0 < len(row[k].strip()) <= 1000 for k in ("reason", "rule"))
                or row.get("tone") not in ("light", "dark")):
            raise ValueError("参考图编号或设计规则无效，请重新选择。")
        product, image = candidates[row["ref"]]
        result["selections"][role] = {k: v for k, v in product.items() if k != "images"} | image | {"reason": row["reason"]}
        result["rules"][role] = row["rule"]
        if role not in ("product", "dimensions"):
            result["photoLayouts"][role] = row["tone"]
    return result
