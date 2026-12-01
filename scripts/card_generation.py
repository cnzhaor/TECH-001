"""Prepare and render independent workbench image requests."""
import json
import re
import uuid
from pathlib import Path

from PIL import Image

from . import product_analysis as analysis
from .collect import image_url, sha
from .nerv import read_env
from .suite import CANVAS
from .image_generation import image_parameters

# Photo-only areas in source pixels, keyed by asset hash so different ads cannot inherit these crops.
PHOTO_REGIONS = {
    "97f48f41acfcc32d0abb6911b26266e0a6112a38aa5b17fe1f4c63c221618ec3":
        ((40, 38, 750, 370), (40, 510, 750, 841)),
    "1c9b203ddc15d99dc3611e071c7227d7adc14314c8bb06ea230ac156bfdd7cbe":
        ((29, 450, 760, 891), (29, 960, 760, 1370)),
    "530eca8a5857e50156e7e6238c4033f1dca5dc485191aee37543551427ea04ce":
        ((30, 480, 760, 1400),),
}


NAMES = {"product": "商品全貌图", "hero": "商品全貌图", "detail": "细节图", "selling_point": "卖点图",
         "function": "功能图", "dimensions": "尺寸图", "scene": "场景图"}


def english_briefs(out, rows, facts, rules, on_translate=None):
    briefs = {}
    translate = {}
    for row in rows:
        role = row["role"]
        brief = row.get("imageBriefEn")
        if isinstance(brief, str) and brief.isascii() and re.search("[a-zA-Z]", brief):
            briefs[role] = brief
        else:
            translate[role] = {"composition": row["compositionZh"], "rule": rules.get(role, ""),
                               "facts": [facts[k]["value"] for k in row["factKeys"]]}
    if translate:
        if on_translate:
            on_translate()
        prompt = ("Translate each reviewed visual brief, design rule and product facts into a single English "
                  "composition instruction. Preserve verified details and numbers. Omit lettering instructions. "
                  "Return a JSON object with the same role keys and English ASCII string values. Source material:\n"
                  + json.dumps(translate, ensure_ascii=False))
        translated = analysis.ask(prompt, None, out / f"brief-translation-{uuid.uuid4().hex}.json")
        if (not isinstance(translated, dict) or translated.keys() != translate.keys()
                or any(not isinstance(v, str) or not v.isascii() or not re.search("[A-Za-z]", v)
                       for v in translated.values())):
            raise ValueError("英文构图说明无效，请重试。")
        briefs.update(translated)
    return briefs


def prepare(out, state, board, assets, *, roles=None, on_translate=None):
    review = out / "review.json"
    selected, facts = analysis.approved(out, review)
    if (board["stage"] != "reviewed" or board["reviewSha256"] != sha(review.read_bytes())
            or board["skuId"] != state["sku"] or selected["skuId"] != state["sku"]
            or board["offerId"] != state["offer"] or selected["offerId"] != state["offer"]):
        raise ValueError("商品或分镜已变更，请重新确认分镜。")
    analysis.validate_plan(board["cards"], facts)
    images = json.loads((out / "input.json").read_bytes())["images"]
    design = board.get("ozonReference") or {}
    rows = [row for row in board["cards"] if roles is None or row["role"] in roles]
    parameters = image_parameters(read_env())
    briefs = english_briefs(out, rows, facts, design.get("rules", {}), on_translate)
    cards = {}
    for row in rows:
        role = row["role"]
        photo = state["photos"].get(role)
        fields = list(dict.fromkeys([state["skuField"]] + ([photo] if photo else [])))
        sources, urls = [], []
        for field in fields:
            item = assets[field]
            digest = sha(Path(item["file"]).read_bytes())
            if digest != item["sha256"] or digest != images[field]["sha256"]:
                raise ValueError("所选实拍已变化，请重新导入。")
            source = {"path": field, "sha256": digest}
            crop = state.get("photoCrops", {}).get(role) or {}
            if crop.get("field") == field:
                source["cropPercent"] = crop["bounds"]
            sources.append(source)
            urls.append(image_url(item["url"]))
        diagram = role == "dimensions" and not photo
        caption = "bottom" if row.get("captionPosition") == "bottom" else "top"
        tone = design.get("photoLayouts", {}).get(role, "light")
        prompt = (
            "Create one finished 3:4 Russian product listing card. Compose the photograph or illustration "
            "and all typography in one pass. The first reference identifies the exact SKU. Additional photos "
            "show details or use. Ignore all text, logos and graphic layouts in reference photos. "
            "Render only the approved Russian copy below, once, in readable lettering. Never render Chinese "
            "characters or translate the copy. Keep all content inside the frame.\n"
            f"Role: {role}. Tone: {tone}. Caption position: {caption}.\n"
            f"Visual composition: {briefs[role]}\n"
            f"Reference regions (left, top, right, bottom percentages): {json.dumps(sources)}\n"
            f"Approved Russian copy:\n{row['copyRu']}"
        )
        if role == "dimensions":
            primary = analysis.dimension_copy_lines(row["copyRu"].splitlines())[0]
            labels, _ = analysis.dimension_axes(primary)
            prompt += ("\nShow the measured product prominently. Place dimension arrows beside its corresponding "
                       "edges, using these verified axis labels: " + ", ".join(labels) + ".")
            if diagram:
                prompt += " Draw a single proportionate product diagram using the SKU reference for identity."
        if re.search(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]", prompt):
            raise ValueError("生图请求含中文，请核对英文构图说明和俄语文案。")
        cards[role] = {"payload": parameters | {"aspect_ratio": "3:4", "image": urls, "prompt": prompt},
                       "sources": sources, "diagram": diagram, "layout": "model"}
    return cards


def frames(batch, state, board, requests, files):
    result = []
    design = board.get("ozonReference") or {}
    for row, filename in zip(board["cards"], files, strict=True):
        role = row["role"]
        attempt = state["cardAttempts"].get(role, 0)
        folder = batch / f"{role}-{attempt}"
        report = json.loads((folder / "result.json").read_bytes())
        request = requests[role]
        if report["state"] != "delivered" or report["request"] != request["payload"]:
            raise ValueError("图位生成记录与分镜不一致。")
        path = folder / report["file"]
        digest = sha(path.read_bytes())
        if digest != report["sha256"] or digest != state["cardDigests"][role]:
            raise ValueError("图位生成文件校验失败。")
        with Image.open(path) as image:
            canvas = image.convert("RGB").resize(CANVAS, Image.Resampling.LANCZOS)
        record = dict(role=role, visualSource="generated", imageSha256=digest, sources=request["sources"],
                      sourceFields=row["sourceFields"], factKeys=row["factKeys"], layout="model",
                      approvedCopy=row["copyRu"].splitlines())
        if role in design.get("selections", {}):
            record.update(designReference=design["selections"][role], designRule=design["rules"][role])
        result.append((filename, canvas, record))
    return result
