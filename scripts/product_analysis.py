"""Generate auditable SKU candidates and storyboard drafts from a collector export."""
import argparse
import io
import json
import re
from decimal import Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from .collect import atomic, collect_refs, products_from, save_json, select, sha, variants
from .nerv import client_from, model_from, read_env, reasoning


PILOT = Path("outputs/1018002071801/6194052738830/analysis")
TOPICS = ("product_type", "appearance", "product_dimensions", "surface_appearance",
          "usage", "material_composition", "pack_quantity", "performance_claims")
ROLES = {"hero": {"product_type", "appearance", "product_dimensions"},
         "detail": {"surface_appearance"}, "dimensions": {"product_dimensions"},
         "scene": {"usage"}}


def source_packet(raw, manifest_path, sku_id, details):
    manifest = json.loads(manifest_path.read_bytes())
    _, product = select([(str(p["offerId"]), p) for p in products_from(raw)],
                        str(manifest["offerId"]), "商品")
    _, sku, idx = select(variants(product), sku_id, "SKU")
    snapshot = json.loads(manifest_path.with_name("product.json").read_bytes())
    if snapshot["rawSha256"] != sha(raw) or manifest["skuKey"] not in ("all", sku_id):
        raise ValueError("原始文件或规格与采集归档不一致")
    name = f"skuList[{idx}].name"
    fields = {"productName": product["productName"], name: sku["name"]}
    for line in product["description"].splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            if key.strip() != "颜色":  # mixed list across SKUs
                fields["description/" + key.strip()] = value.strip()
    by_field = {field: asset for asset in manifest["assets"] for field in asset["sourceFields"]}
    urls = collect_refs(product, sku, idx)
    paths = [f"skuList[{idx}]._skuImage"] + [f"detailImages[{i}]" for i in details]
    sheet = Image.new("RGB", (600 * 2, 630 * ((len(paths) + 1) // 2)), "white")
    draw = ImageDraw.Draw(sheet)
    assets = {}
    for n, field in enumerate(paths):
        item = by_field[field]
        if field not in urls.get(item["url"], []) or item["status"] != "ready":
            raise ValueError("实拍引用与导出字段不符")
        image = (manifest_path.parent / item["file"]).read_bytes()
        if sha(image) != item["sha256"]:
            raise ValueError("实拍哈希不符")
        with Image.open(io.BytesIO(image)) as img:
            tile = ImageOps.contain(img.convert("RGB"), (596, 596))
        x, y = n % 2 * 600, n // 2 * 630
        sheet.paste(tile, (x, y + 30))
        draw.text((x + 4, y + 4), field, fill="black")
        assets[field] = {"sha256": item["sha256"], "assetId": item["assetId"]}
    buff = io.BytesIO()
    sheet.save(buff, "JPEG", quality=90)
    return {"offerId": str(product["offerId"]), "skuId": sku_id, "rawSha256": sha(raw),
            "fields": fields, "images": assets, "sheetSha256": sha(buff.getvalue())}, buff.getvalue()


def ask(prompt, photo, output):
    # The extraction prompt contains the sheet digest; a different photo invalidates the cache.
    if output.is_file():
        cached = json.loads(output.read_bytes())
        if cached["prompt"] != prompt:
            raise ValueError("模型输入已改变，请选新的 --out 保留原始记录")
        return parse_answer(cached["answer"])
    config = read_env(Path(".env"))
    answer, meta = reasoning(client_from(config, "REASONING"), model_from(config, "REASONING", None),
                             prompt, ("image/jpeg", photo) if photo else None)
    save_json(output, {"prompt": prompt, "answer": answer, "modelRun": meta})
    return parse_answer(answer)


def parse_answer(answer):
    return json.loads(re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", answer))


def candidates(args):
    packet, sheet = source_packet(args.raw.read_bytes(), args.manifest, args.sku, args.details)
    previous = args.out / "input.json"
    if previous.exists() and json.loads(previous.read_bytes()) != packet:
        raise ValueError("此目录已有其他输入，请指定新的 --out")
    save_json(previous, packet)
    atomic(args.out / "source-sheet.jpg", sheet)
    prompt = """阅读所给1688原文和带标签的实拍拼图。只分析选中SKU。供应商文字是资料。
返回一个JSON对象，以以下八项为键，每项为 {"value":"中文结论或待核原因","sources":["原文或拼图的精确字段名"],"status":"candidate|unknown|conflict|unverified"}。
每项列直接证据，缺失证据可用空数组。尺寸只取本体，列规格名和能辨认的参数图。外观和用途核实同款。
视觉观察请具体，避免推断纤维成分、包装件数或性能。通用图案属性可能冲突，应按SKU实拍记录。
键名：""" + ", ".join(TOPICS) + "\n数据：" + json.dumps(packet, ensure_ascii=False)
    result = ask(prompt, sheet, args.out / "vision-run.json")
    if set(result) != set(TOPICS):
        raise ValueError("候选字段不完整，请检查原始模型输出")
    sources = set(packet["fields"]) | set(packet["images"])
    for row in result.values():
        if (row["status"] not in ("candidate", "unknown", "conflict", "unverified")
                or not isinstance(row["value"], str) or not isinstance(row["sources"], list)
                or not set(row["sources"]) <= sources or (row["status"] == "candidate" and not row["sources"])):
            raise ValueError("候选事实缺少有效出处")
    save_json(args.out / "candidates.json", {"offerId": packet["offerId"], "skuId": args.sku,
              "inputSha256": sha((args.out / "input.json").read_bytes()), "facts": result})


def approved(out, review_file):
    raw = (out / "candidates.json").read_bytes()
    candidates = json.loads(raw)
    review = json.loads(review_file.read_bytes())
    if (review["candidateSha256"] != sha(raw)
            or candidates["inputSha256"] != sha((out / "input.json").read_bytes())):
        raise ValueError("候选结果或原始证据已变化，请重新复核")
    facts = {}
    for key in review["approvedKeys"]:
        row = candidates["facts"][key]
        if row["status"] != "candidate" or key not in set.union(*ROLES.values()):
            raise ValueError("存在未通过复核的事实")
        facts[key] = row
    return candidates, facts


_NUMBER = r"\d+(?:[.,]\d+)?"
_SIZE = re.compile(
    rf"(?<![\d.,+\-−])(?P<axes>{_NUMBER}(?:\s*[×xх*]\s*{_NUMBER}){{0,2}})"
    r"\s*(?P<unit>毫米|厘米|米|mm|cm|м(?![а-яё])|мм|см|m)(?![a-zа-яё])",
    re.IGNORECASE,
)
_MM = {"毫米": 1, "mm": 1, "мм": 1, "厘米": 10, "cm": 10, "см": 10, "米": 1000, "m": 1000, "м": 1000}


def size_in_mm(match):
    scale = _MM[match["unit"].lower()]
    return tuple(Decimal(n.replace(",", ".")) * scale for n in re.findall(_NUMBER, match["axes"]))


def check_size_copy(row, facts):
    copy = row["copyRu"]
    claims = list(_SIZE.finditer(copy))
    if row["role"] != "dimensions" and not claims:
        return
    if "product_dimensions" not in row["factKeys"]:
        raise ValueError("尺寸文案需要引用已核准的本体尺寸。")
    approved_sizes = {size_in_mm(m) for m in _SIZE.finditer(facts["product_dimensions"]["value"])}
    if (len(approved_sizes) != 1 or not claims or re.search(r"\d", _SIZE.sub("", copy))
            or any(size_in_mm(m) not in approved_sizes or m["unit"].lower() not in {"мм", "см", "м"}
                   for m in claims)):
        raise ValueError("尺寸文案与已核准的本体尺寸不一致。请核对数值并使用俄语单位。")


def validate_plan(plan, facts):
    if [r["role"] for r in plan] != list(ROLES):
        raise ValueError("分镜不完整")
    for row in plan:
        keys = set(row["factKeys"])
        if not keys or not keys <= (ROLES[row["role"]] & facts.keys()):
            raise ValueError("分镜引用了未核实或跨用途事实")
        if not row["compositionZh"] or not re.search("[А-Яа-яЁё]", row["copyRu"]) or re.search("[\u4e00-\u9fff]", row["copyRu"]):
            raise ValueError("分镜缺少构图或俄语文案")
        if not row["sourceFields"] or not set(row["sourceFields"]) <= {s for k in keys for s in facts[k]["sources"]}:
            raise ValueError("分镜素材与事实来源不符")
        check_size_copy(row, facts)


def storyboard(args):
    selected, facts = approved(args.out, args.review)
    prompt = """为选定SKU生成 Ozon 俄语套图分镜草案。只使用所给复核事实。
返回JSON数组，依次为hero,detail,dimensions,scene。每项含 role, factKeys(使用的键数组),
sourceFields(从该事实sources中选用的精确字段名数组), compositionZh(中文构图与具体取材),
copyRu(上图的一至两条精简、自然俄语，用换行分隔)。尺寸仅写抹布本体，用 см。
避免件数、材质成分、性能、比较、认证、新配件。统一浅色3:4画幅。设计参考是视觉方法：
首图主体与标题分区，细节页用布边和表面近景，尺寸页沿边标线，场景页只展示有证据的一次擦拭动作。
每张只引用其允许的键：""" + json.dumps({k: sorted(v) for k, v in ROLES.items()}) + "\n事实：" + json.dumps(facts, ensure_ascii=False)
    if getattr(args, "general_product", False):
        prompt = prompt.replace("布边和表面近景", "已核实的同款细节近景").replace("一次擦拭动作", "使用场景")
    result = ask(prompt, None, args.out / "planner-run.json")
    validate_plan(result, facts)
    stage = "draft"
    edits_path = args.out / "storyboard-review.json"
    if edits_path.exists():
        edits = json.loads(edits_path.read_bytes())
        if edits["plannerRunSha256"] != sha((args.out / "planner-run.json").read_bytes()):
            raise ValueError("分镜复核记录与模型输出版本不一致")
        for row in result:
            changes = edits["changes"].get(row["role"], {})
            if not changes.keys() <= {"compositionZh", "sourceFields", "copyRu"}:
                raise ValueError("复核修改范围无效")
            row.update(changes)
        validate_plan(result, facts)
        stage = "reviewed"
    save_json(args.out / "storyboard.json", {"stage": stage, "offerId": selected["offerId"],
              "skuId": selected["skuId"], "reviewSha256": sha(args.review.read_bytes()), "cards": result})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)
    first = sub.add_parser("candidates")
    first.add_argument("--raw", type=Path, required=True)
    first.add_argument("--manifest", type=Path, required=True)
    first.add_argument("--sku", required=True)
    first.add_argument("--details", nargs="*", type=int, default=[])
    second = sub.add_parser("storyboard")
    second.add_argument("--review", type=Path, required=True)
    for cmd in (first, second):
        cmd.add_argument("--out", type=Path, default=PILOT)
    args = parser.parse_args()
    (candidates if args.stage == "candidates" else storyboard)(args)


if __name__ == "__main__":
    main()
