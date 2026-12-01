"""Prepare and render independent workbench image requests."""
import json
import re
import uuid
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import card_composition as composition, product_analysis as analysis
from .collect import atomic, image_url, save_json, sha
from .nerv import read_env
from .suite import CANVAS, png_bytes
from .image_generation import image_parameters

NAMES = {"product": "商品全貌图", "hero": "商品全貌图", "detail": "细节图", "selling_point": "卖点图",
         "function": "功能图", "dimensions": "尺寸图", "scene": "场景图"}

CAPTION_MARGIN = 48
CAPTION_PADDING_X = 32
CAPTION_PADDING_Y = 24
CAPTION_MAX_HEIGHT = 420
CAPTION_SIZES = {"headline": 58, "body": 38, "badge": 36, "dimension": 44}
CAPTION_FONTS = {
    True: (
        Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf"),
    ),
    False: (
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
        Path("/Library/Fonts/Arial.ttf"),
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
        Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf"),
        Path.home() / "Library/Fonts/Arial.ttf",
        Path.home() / ".local/share/fonts/Arial.ttf",
    ),
}


@lru_cache(maxsize=32)
def caption_font(size, bold=True):
    for path in CAPTION_FONTS[bold]:
        if path.is_file():
            return ImageFont.truetype(str(path), size=size)
    raise ValueError("找不到支持俄语的系统字体，请安装 Arial、DejaVu Sans 或 Noto Sans。")


def caption_layout(copy, styles=None, *, width=CANVAS[0]):
    if not isinstance(copy, str) or not copy.strip():
        raise ValueError("俄语文案不能为空。")
    paragraphs = copy.splitlines()
    styles = styles if styles is not None else ["headline", *("body" for _ in paragraphs[1:])]
    if (not isinstance(styles, list) or len(styles) != len(paragraphs)
            or any(not isinstance(style, str) or style not in CAPTION_SIZES for style in styles)):
        raise ValueError("文案版式与文案行数不一致。")
    max_width = width - 2 * (CAPTION_MARGIN + CAPTION_PADDING_X)
    for scale in range(100, 49, -5):
        blocks = []
        for paragraph, style in zip(paragraphs, styles, strict=True):
            size = max(24, CAPTION_SIZES[style] * scale // 100)
            font = caption_font(size, bold=style != "body")
            words = paragraph.split()
            if not words:
                raise ValueError("俄语文案不能包含空行。")
            lines = []
            line = ""
            for word in words:
                if font.getlength(word) > max_width:
                    break
                candidate = f"{line} {word}".strip()
                if line and font.getlength(candidate) > max_width:
                    lines.append(line)
                    line = word
                else:
                    line = candidate
            else:
                lines.append(line)
                heights = [font.getbbox(text)[3] - font.getbbox(text)[1] for text in lines]
                spacing = max(4, size // 5)
                height = sum(heights) + spacing * max(0, len(lines) - 1)
                blocks.append({"style": style, "font": font, "lines": lines,
                               "heights": heights, "spacing": spacing, "height": height})
                continue
            break
        else:
            content_height = sum(block["height"] + (20 if block["style"] == "badge" else 0)
                                 for block in blocks)
            content_height += 10 * max(0, len(blocks) - 1)
            panel_height = content_height + 2 * CAPTION_PADDING_Y
            if panel_height <= CAPTION_MAX_HEIGHT:
                return blocks, panel_height
    raise ValueError("俄语文案无法排入图片标题区域，请缩短文案或减少换行。")


def render_caption(image, copy, position="top", tone="light", styles=None, *, width=None):
    width = width or image.width
    blocks, panel_height = caption_layout(copy, styles, width=width)
    draw_layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(draw_layer)
    text_width = max(block["font"].getlength(line) for block in blocks for line in block["lines"])
    panel_width = min(width - 2 * CAPTION_MARGIN,
                      max(320, int(text_width + 2 * CAPTION_PADDING_X)))
    left = (width - panel_width) // 2
    top = CAPTION_MARGIN if position != "bottom" else image.height - CAPTION_MARGIN - panel_height
    if position == "middle":
        top = (image.height - panel_height) // 2
    if tone == "dark":
        background, foreground = (25, 39, 34, 238), (255, 255, 255, 255)
        body_foreground = (205, 214, 207, 255)
    else:
        background, foreground = (255, 250, 239, 238), (35, 43, 37, 255)
        body_foreground = (87, 96, 89, 255)
    draw.rounded_rectangle((left, top, left + panel_width, top + panel_height),
                           radius=18, fill=background)
    y = top + CAPTION_PADDING_Y
    for index, block in enumerate(blocks):
        font = block["font"]
        if block["style"] == "badge":
            badge_width = min(panel_width - 24, int(max(font.getlength(line) for line in block["lines"]) + 40))
            badge_height = block["height"] + 20
            badge_left = (width - badge_width) // 2
            draw.rounded_rectangle((badge_left, y, badge_left + badge_width, y + badge_height),
                                   radius=14, fill=(230, 180, 0, 255))
            text_color = (28, 31, 29, 255)
            text_y = y + 10
        else:
            text_color = foreground if block["style"] != "body" else body_foreground
            text_y = y
        for line, height in zip(block["lines"], block["heights"], strict=True):
            bounds = draw.textbbox((0, 0), line, font=font)
            x = (width - (bounds[2] - bounds[0])) // 2
            draw.text((x - bounds[0], text_y - bounds[1]), line, font=font, fill=text_color)
            text_y += height + block["spacing"]
        y += block["height"] + (20 if block["style"] == "badge" else 0)
        y += 10 if index < len(blocks) - 1 else 0
    return Image.alpha_composite(image.convert("RGBA"), draw_layer).convert("RGB")


def english_briefs(out, rows, facts, on_translate=None, *, facts_only=False):
    briefs = {}
    translate = {}
    for row in rows:
        role = row["role"]
        brief = row.get("imageBriefEn")
        if not facts_only and isinstance(brief, str) and brief.isascii() and re.search("[a-zA-Z]", brief):
            briefs[role] = brief
        else:
            keys = dict.fromkeys(["product_type", "appearance", *row["factKeys"]])
            translate[role] = {"facts": [facts[k]["value"] for k in keys if k in facts]}
            if not facts_only:
                translate[role]["composition"] = row["compositionZh"]
    if translate:
        if on_translate:
            on_translate()
        prompt = ("Write one English composition instruction per role using only the supplied product facts "
                  "and any accompanying visual brief. Keep the real product and use settings supported by its "
                  "evidence. If the use setting is unknown, use a neutral backdrop. Omit lettering instructions. "
                  "Return a JSON object with the same role keys and English ASCII string values. Source material:\n"
                  + json.dumps(translate, ensure_ascii=False))
        translated = analysis.ask(prompt, None, out / f"brief-translation-{uuid.uuid4().hex}.json")
        if (not isinstance(translated, dict) or translated.keys() != translate.keys()
                or any(not isinstance(v, str) or not v.isascii() or not re.search("[A-Za-z]", v)
                       for v in translated.values())):
            raise ValueError("英文构图说明无效，请重试。")
        briefs.update(translated)
    return briefs


def composition_requests(rows, state, images, design, facts=None):
    requests = {}
    for row in rows:
        role = row["role"]
        measurement = row.get("measurement")
        if role == "dimensions" and row.get("purpose") != "alternate":
            measurement = composition.dimension_anchors(row["copyRu"], measurement)
        photos = []
        if (measurement or {}).get("mode") not in composition.PHOTO_FREE:
            subject = row.get("subjectField") or state["skuField"]
            fields = [(subject, row["subjectCrop"])]
            if second := row.get("secondPhoto"):
                fields.append((second["field"], second["crop"]))
            photos = [{"path": field, "sha256": images[field]["sha256"], "use": "verified-product",
                       "cropPercent": crop} for field, crop in fields]
        reference = design.get("selections", {}).get(role, {})
        requested = design.get("layoutStyles", {}).get(role, "top")
        supported = {"top"}
        if role in {"product", "selling_point"} and len(photos) == 1:
            supported.add("side")
        if role == "detail" and row.get("callouts"):
            supported.add("callout")
        if row.get("presentation") in {"action", "environment"}:
            supported.add(row["presentation"])
        layout = "measurement" if measurement else requested if requested in supported else "top"
        note = reference.get("layoutNote")
        if requested != layout and requested != "top":
            note = "已按当前图位的测量证据、实拍或引线设置调整版式。"
        if layout == "side":
            try:
                caption_layout(row["copyRu"], row.get("copyStyles"), width=composition.SIDE_PHOTO[0])
            except ValueError:
                layout, note = "top", "侧栏无法容纳文案，已改用顶部标题。"
        position = "top" if design.get("layoutStyles") and layout in {"top", "callout", "action", "environment"} else (
            row.get("captionPosition", "top"))
        recipe = {"photos": photos, "position": position,
                  "role": role, "purpose": row.get("purpose"),
                  "displayFact": row.get("displayFact"), "presentation": row.get("presentation"),
                  "tone": design.get("photoLayouts", {}).get(role, design.get("tone", "light")),
                  "layoutStyle": layout, "requestedLayout": requested, "layoutReason": note,
                  "reference": {"id": reference["id"], "number": reference["number"]} if "id" in reference and "number" in reference else None,
                  "measurement": measurement, "callouts": row.get("callouts", []),
                  "labels": row.get("panelLabels", [])}
        if measurement:
            recipe["measurementEvidence"] = (facts or {}).get("product_dimensions")
        payload = {}
        if row.get("background") == "model":
            environment = row.get("imageBriefEn", "")
            if not isinstance(environment, str) or not environment.isascii():
                environment = ""
            prompt = (
                "Generate an empty, photorealistic 3:4 environment plate for compositing a product later. "
                "Leave a large blank area in the lower half. Exclude the product, other foreground objects, "
                "people, hands, words, icons and markings. Treat the following only as context for the setting "
                "and lighting, disregarding any directions to depict the product or an action: " + environment
            )
            payload = image_parameters(read_env()) | {"aspect_ratio": "3:4", "prompt": prompt}
        requests[role] = {"layout": "composed", "copyLayout": "overlay", "sources": photos,
                          "composition": recipe, "payload": payload}
    return requests


def compose_attempt(folder, request, row, assets, background=None):
    recipe = request["composition"]
    styles = row.get("copyStyles") or analysis.default_copy_styles(row["role"], row["copyRu"])
    _, height = caption_layout(row["copyRu"], styles)
    canvas, boxes = composition.compose(recipe, assets, background, caption_height=height)
    image = png_bytes(canvas)
    atomic(folder / "composed.png", image)
    composition.draw_annotations(canvas, boxes, recipe, row["copyRu"], caption_font(30))
    if recipe.get("measurement") or recipe.get("callouts") or recipe.get("labels"):
        annotated = png_bytes(canvas)
        atomic(folder / "annotated.png", annotated)
    else:
        annotated = None
    if recipe.get("layoutStyle") == "side":
        final = render_caption(canvas, row["copyRu"], "middle", recipe["tone"], styles, width=composition.SIDE_PHOTO[0])
    elif (recipe.get("measurement") or {}).get("mode") == "spec":
        final = render_caption(canvas, row["copyRu"], "middle", recipe["tone"], styles)
    else:
        final = render_caption(canvas, row["copyRu"], recipe["position"], recipe["tone"], styles)
    final = png_bytes(final)
    atomic(folder / "preview.png", final)
    visual_source = "photo" if recipe["photos"] else recipe["measurement"]["mode"]
    return {"state": "delivered", "request": request["payload"], "file": "composed.png", "sha256": sha(image),
            "previewSha256": sha(final), "visualSource": visual_source, "composition": recipe,
            "annotatedSha256": sha(annotated) if annotated else None}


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
    for row in rows:
        caption_layout(row["copyRu"], row.get("copyStyles") or
                       analysis.default_copy_styles(row["role"], row["copyRu"]))
    integrated = board.get("compositionVersion") == composition.VERSION
    if not rows:
        return {}
    parameters = image_parameters(read_env())
    briefs = english_briefs(out, rows, facts, on_translate,
                            facts_only=bool(design.get("selections") and not board.get("styleOnlyReference")))
    sku_asset = assets[state["skuField"]]
    cards = {}
    for row in rows:
        role = row["role"]
        measured = role == "dimensions" and row.get("purpose") != "alternate"
        if integrated and measured and len(analysis.dimension_copy_lines(row["copyRu"])) != 1:
            raise ValueError("尺寸图需要在一行填写已核准的本体尺寸。")
        photo = state["photos"].get(role)
        candidates = [photo, *row["sourceFields"]]
        if role in {"product", "hero", "dimensions"} and (not photo or photo == state["skuField"]):
            candidates = [*facts.get("appearance", {}).get("sources", []), *candidates]
        fields = [field for field in dict.fromkeys(candidates)
                  if isinstance(field, str) and field.startswith("detailImages[") and field in images]
        sources, urls = [], []
        for field in fields:
            item = assets[field]
            if item["sha256"] == sku_asset["sha256"] or item["url"] == sku_asset["url"]:
                continue
            digest = sha(Path(item["file"]).read_bytes())
            if digest != item["sha256"] or digest != images[field]["sha256"]:
                raise ValueError("所选实拍已变化，请重新导入。")
            source = {"path": field, "sha256": digest}
            crop = state.get("photoCrops", {}).get(role) or {}
            if crop.get("field") == field:
                source["cropPercent"] = crop["bounds"]
            sources.append(source)
            urls.append(image_url(item["url"]))
        diagram = measured and not integrated and not urls
        caption = "bottom" if row.get("captionPosition") == "bottom" else "top"
        layout = analysis.reference_layout(design, role)
        if layout == "side":
            try:
                caption_layout(row["copyRu"], row["copyStyles"], width=composition.SIDE_PHOTO[0])
                caption = "left"
            except ValueError:
                layout = "top"
        prompt = (
            "Create an image-only 3:4 product listing visual. Do not render text, letters, words, numbers, "
            "logos, watermarks, labels, signs, or symbols. Do not copy any marks or writing visible in the "
            "references. Leave a clean, uncluttered area at the specified edge for a caption to be added later. "
            "Use the verified product description and any attached supplier detail photos for product "
            "identity, color, texture, construction, action and setting. Render the product and its "
            "surroundings together in one coherent photograph with natural contact, light and shadows. "
            "Do not paste reference rectangles, reproduce supplier layouts or make a collage.\n"
            f"Role: {role}. Leave caption space at the {caption}.\n"
            f"Visual composition: {briefs[role]}\n"
            f"Reference regions (left, top, right, bottom percentages): {json.dumps(sources)}\n"
        )
        style_reference = None
        if layout:
            selection = design["selections"][role]
            style_reference = {"id": selection.get("id"), "number": selection.get("number"), "layout": layout}
            prompt += "\nLayout only: " + analysis.STYLE_LAYOUTS[layout]
        if integrated and measured:
            prompt += (
                "\nFor this size card, show one full, realistic product in its measured configuration with a clear "
                "view of the silhouette and measured edges. Preserve the real finish, shape and proportions. "
                "For flat products, use a straight overhead view. Leave clear margins around the complete "
                "product for dimension lines and keep the product clear of the caption area. "
                "Use the brief for viewpoint, arrangement and lighting only. If the brief asks for a schematic, "
                "arrows or labels, omit those elements. The verified measurements will be typeset separately."
            )
        elif measured:
            prompt += ("\nShow the measured product prominently. Include simple unlabeled dimension arrows "
                       "parallel to the two measured edges; do not put numbers or text on the arrows.")
            if diagram:
                prompt += " Draw a single proportionate, unlabelled product diagram based on the verified description."
        if re.search(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]", prompt):
            raise ValueError("生图请求含中文，请核对英文构图说明和俄语文案。")
        payload = parameters | {"aspect_ratio": "3:4", "prompt": prompt}
        if urls:
            payload["image"] = urls
        cards[role] = {"payload": payload, "sources": sources, "diagram": diagram,
                       "layout": "model", "copyLayout": "overlay", "referencePolicy": "detail-and-layout"}
        if style_reference:
            cards[role]["styleReference"] = style_reference
        if integrated and measured:
            cards[role]["measurementEvidence"] = facts["product_dimensions"]
            cards[role]["locateDimensions"] = True
    return cards


def measurement_geometry(copy, answer):
    if not isinstance(answer, dict):
        raise ValueError("无法在成图中定位已核准尺寸的端点。")
    geometry = composition.dimension_anchors(copy, {
        "mode": "photo", "shape": answer.get("shape"), "endpoints": answer.get("endpoints"),
    })
    segments = geometry["endpoints"]
    if (any(max(abs(x1 - x0), abs(y1 - y0)) < 5
            for x0, y0, x1, y1 in segments)
            or len({tuple(sorted((tuple(line[:2]), tuple(line[2:])))) for line in segments}) != len(segments)):
        raise ValueError("尺寸线太短或重复，请重新定位商品边界。")
    if geometry["shape"] == "rectangle":
        x0, y0, x1, y1 = segments[0]
        x2, y2, x3, y3 = segments[1]
        if (abs(x1 - x0) <= abs(y1 - y0) or abs(y3 - y2) <= abs(x3 - x2)
                or max(abs(x1 - x3), abs(y1 - y3)) > 4):
            raise ValueError("长宽标注需要对应商品底边和右边，并指向同一个角。")
    return geometry


def locate_dimensions(folder, row, request, report):
    output = folder / "dimension-anchors.json"
    if output.is_file():
        anchors = json.loads(output.read_bytes())
        if anchors["imageSha256"] == report["sha256"]:
            measurement_geometry(row["copyRu"], anchors["geometry"])
            return
        raise ValueError("尺寸端点与当前底图不匹配。")
    with Image.open(folder / report["file"]) as image:
        buffer = BytesIO()
        image.convert("RGB").resize(CANVAS, Image.Resampling.LANCZOS).save(buffer, "JPEG", quality=90)
    labels, _ = analysis.dimension_axes(analysis.dimension_copy_lines(row["copyRu"])[0])
    prompt = (
        "Locate the visible physical endpoints of each product measurement on this generated image. "
        "Return only a JSON object with shape (line, diameter, rectangle, cylinder or box) and endpoints. "
        "Use one array [x1,y1,x2,y2] per measurement, in the supplied order, with integer coordinates "
        "from 0 to 100 relative to the entire image, origin at top left. Start horizontal edges on the left "
        "and vertical edges at the top. For length and width of a flat rectangle use adjacent bottom and "
        "right edges, including their shared corner. Use the product edge, excluding background and shadows. "
        "Use the evidence to map each measurement to the correct visible part. Return null if a required "
        "edge, diameter or endpoint cannot be identified. Do not invent any measurements."
        + "\nApproved measurements in order: " + json.dumps(labels, ensure_ascii=False)
        + "\nMeasurement evidence: " + request["measurementEvidence"]["value"]
    )
    run = folder / f"dimension-location-{uuid.uuid4().hex}.json"
    geometry = measurement_geometry(row["copyRu"], analysis.ask(prompt, buffer.getvalue(), run))
    save_json(output, {"imageSha256": report["sha256"], "geometry": geometry})


def frames(batch, state, board, requests, files):
    result = []
    design = board.get("ozonReference") or {}
    for row, filename in zip(board["cards"], files, strict=True):
        role = row["role"]
        attempt = state["cardAttempts"].get(role, 0)
        folder = batch / f"{role}-{attempt}"
        report = json.loads((folder / "result.json").read_bytes())
        request = requests[role]
        if (folder / "attempt.json").is_file():
            request = json.loads((folder / "attempt.json").read_bytes())
        row = request.get("row", row)
        if report["state"] != "delivered" or report["request"] != request["payload"]:
            raise ValueError("图位生成记录与分镜不一致。")
        path = folder / report["file"]
        digest = sha(path.read_bytes())
        if digest != report["sha256"] or digest != state["cardDigests"][role]:
            raise ValueError("图位生成文件校验失败。")
        with Image.open(path) as image:
            canvas = image.convert("RGB").resize(CANVAS, Image.Resampling.LANCZOS)
        copy_layout = request.get("copyLayout", "model")
        styles = None
        geometry = None
        if request["layout"] == "composed":
            preview = (folder / "preview.png").read_bytes()
            if sha(preview) != report["previewSha256"]:
                raise ValueError("审核预览文件校验失败。")
            with Image.open(folder / "preview.png") as image:
                canvas = image.convert("RGB")
            styles = row["copyStyles"]
        elif copy_layout == "overlay":
            styles = row.get("copyStyles") or analysis.default_copy_styles(role, row["copyRu"])
            tone = design.get("photoLayouts", {}).get(role, "light")
            if request.get("locateDimensions"):
                anchors = json.loads((folder / "dimension-anchors.json").read_bytes())
                if anchors["imageSha256"] != digest:
                    raise ValueError("尺寸端点与当前底图不匹配。")
                geometry = measurement_geometry(row["copyRu"], anchors["geometry"])
                composition.draw_annotations(canvas, [(0, 0, *canvas.size)],
                                             {"tone": tone, "measurement": geometry}, row["copyRu"],
                                             caption_font(36), edge_labels=True)
            if request.get("styleReference", {}).get("layout") == "side":
                canvas = render_caption(canvas, row["copyRu"], "middle", tone, styles,
                                        width=composition.SIDE_PHOTO[0])
            else:
                canvas = render_caption(canvas, row["copyRu"], row.get("captionPosition", "top"), tone, styles)
        elif copy_layout != "model":
            raise ValueError("图片文案排版方式无效。")
        record = dict(role=role, purpose=row.get("purpose"), visualSource=report.get("visualSource", "generated"), imageSha256=digest,
                      sources=request["sources"], sourceFields=row["sourceFields"], factKeys=row["factKeys"],
                      layout=request["layout"],
                      copyLayout=copy_layout, copyStyles=styles,
                      approvedCopy=row["copyRu"].splitlines())
        if request["layout"] == "composed":
            record.update(composition=request["composition"], purpose=row.get("purpose"),
                          review=state.get("cardReviews", {}).get(role))
        if "measurementEvidence" in request:
            record["measurementEvidence"] = request["measurementEvidence"]
        if geometry:
            record["measurementGeometry"] = geometry
        if "styleReference" in request:
            record["styleReference"] = request["styleReference"]
        if role in design.get("selections", {}):
            record.update(designReference=design["selections"][role], designRule=design["rules"][role])
        result.append((filename, canvas, record))
    return result
