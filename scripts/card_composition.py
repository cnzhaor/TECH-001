"""Compose listing cards from verified product pixels and measured annotations."""
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

from . import product_analysis as analysis
from .collect import sha
from .suite import CANVAS

VERSION = 1
SCENES = {"function", "scene"}
LABELS = {"line": 1, "rectangle": 2, "diameter": 1, "cylinder": 2, "box": 3}
PHOTO_FREE = {"diagram", "spec"}
SIDE_PHOTO = (480, 118, 1004, 1322)
PRESENTATIONS = {"function": {"action", "usage"}, "scene": {"environment", "static"}}
FALLBACK_COPY = {"usage": "Назначение товара", "static": analysis.STATIC_SCENE_COPY}
SCHEMATIC_AXES = {
    "line": [[0, 100, 100, 100]],
    "rectangle": [[0, 100, 100, 100], [0, 0, 0, 100]],
    "diameter": [[0, 50, 100, 50]],
    "cylinder": [[0, 50, 100, 50], [100, 0, 100, 100]],
    "box": [[0, 100, 100, 100], [0, 0, 0, 100]],
}


def valid_crop(crop):
    return (isinstance(crop, list) and len(crop) == 4
            and all(type(value) is int and 0 <= value <= 100 for value in crop)
            and crop[2] - crop[0] >= 5 and crop[3] - crop[1] >= 5)


def coordinate(value, count):
    return isinstance(value, list) and len(value) == count and all(
        type(number) is int and 0 <= number <= 100 for number in value
    )


def dimension_anchors(copy, supplied=None):
    lines = analysis.dimension_copy_lines(copy)
    axes = analysis.dimension_axes(lines[0])[0] if len(lines) == 1 else []
    if not axes:
        raise ValueError("尺寸图需要一行已核准的本体尺寸。")
    if not all(value > 0 for value in analysis.dimension_axes(lines[0])[1]):
        raise ValueError("尺寸必须大于零。")
    if supplied is None:
        supplied = {"mode": "spec"}
    if isinstance(supplied, dict) and supplied.get("mode") == "spec":
        return {"mode": "spec"}
    if not isinstance(supplied, dict) or LABELS.get(supplied.get("shape")) != len(axes):
        raise ValueError("尺寸标注形状与已核准的尺寸数量不一致。")
    if supplied.get("mode", "photo") not in {"photo", "diagram"}:
        raise ValueError("请选择实拍测量线或独立尺寸示意。")
    if supplied.get("mode") == "diagram":
        return supplied | {"endpoints": SCHEMATIC_AXES[supplied["shape"]]}
    endpoints = supplied.get("endpoints")
    if not isinstance(endpoints, list) or len(endpoints) != len(axes) or any(
        not coordinate(line, 4) or line[:2] == line[2:] for line in endpoints
    ):
        raise ValueError("请为每条尺寸线填写两个不同的端点。")
    return supplied


def detail_labels(values, copy):
    if not isinstance(values, list) or len(values) > 3:
        raise ValueError("每张图片最多设置三个细节标注。")
    for label in values:
        if (not isinstance(label, dict) or not coordinate(label.get("point"), 2)
                or not isinstance(label.get("text"), str) or not 1 <= len(label["text"]) <= 55
                or label["text"].lower() not in copy.lower()):
            raise ValueError("细节标注须使用已审核文案中的词组和有效的图片坐标。")
    return values


def photo(source, crop, assets):
    item = assets[source["path"]]
    path = Path(item["file"])
    if item["sha256"] != source["sha256"] or sha(path.read_bytes()) != source["sha256"]:
        raise ValueError("同款实拍已变更，请重新导入素材。")
    with Image.open(path) as original:
        image = ImageOps.exif_transpose(original).convert("RGBA")
    if not valid_crop(crop):
        raise ValueError("请确认同款商品实拍的裁切范围。")
    box = tuple(round(value * size / 100) for value, size in zip(crop, (*image.size, *image.size)))
    if box[2] <= box[0] or box[3] <= box[1]:
        raise ValueError("裁切区域没有可用的商品像素。")
    return image.crop(box)


def overlapping_crop(a, b):
    if a["sha256"] != b["sha256"]:
        return False
    x0, y0, x1, y1 = a["cropPercent"]
    bx0, by0, bx1, by1 = b["cropPercent"]
    overlap = max(0, min(x1, bx1) - max(x0, bx0)) * max(0, min(y1, by1) - max(y0, by0))
    union = (x1-x0)*(y1-y0) + (bx1-bx0)*(by1-by0) - overlap
    return union > 0 and overlap / union >= 0.7


def check_materials(recipes, assets):
    """Report observable conflicts for the operator reviewing each card."""
    warnings = {role: [] for role in recipes}
    earlier = []
    for role, recipe in recipes.items():
        if reason := recipe.get("layoutReason"):
            warnings[role].append({"code": "layout", "message": reason})
        if not recipe["photos"]:
            continue
        primary = recipe["photos"][0]
        item = assets[primary["path"]]
        width, height = item.get("width"), item.get("height")
        if not width or not height:
            with Image.open(item["file"]) as image:
                width, height = image.size
        left, top, right, bottom = primary["cropPercent"]
        w = round(width * (right-left) / 100)
        h = round(height * (bottom-top) / 100)
        if min(w, h) < 160:
            warnings[role].append({"code": "small_crop", "message": f"原始裁切仅 {w} × {h} 像素，请核对放大后能否看清。"})
        if role == "product":
            warnings[role].append({"code": "outline", "message": "核对单件商品轮廓是否完整，裁切内是否混入其他商品。"})
        if recipe.get("presentation") in FALLBACK_COPY:
            warnings[role].append({"code": "static", "message": "本图采用静态展示，已使用与画面对应的标题。"})
        if recipe.get("measurement"):
            continue
        for other, previous in earlier:
            if overlapping_crop(primary, previous):
                warnings[role].append({"code": "repeat_crop", "role": other,
                                       "message": "与另一图位使用相同或高度重叠的实拍裁切。"})
        earlier.append((role, primary))
    return warnings


def place(canvas, subject, bounds):
    left, top, right, bottom = bounds
    fitted = ImageOps.contain(subject, (right - left, bottom - top), Image.Resampling.LANCZOS)
    x = (left + right - fitted.width) // 2
    y = (top + bottom - fitted.height) // 2
    canvas.paste(fitted, (x, y), fitted)
    return (x, y, x + fitted.width, y + fitted.height)


def compose(recipe, assets, background=None, *, caption_height=0):
    position = recipe["position"]
    paper = "#f5f1e8" if recipe["tone"] == "light" else "#28362e"
    canvas = background.convert("RGB").resize(CANVAS, Image.Resampling.LANCZOS) if background else Image.new("RGB", CANVAS, paper)
    inset = max(150, caption_height + 80)
    top, bottom = (inset, CANVAS[1] - 120) if position == "top" else (120, CANVAS[1] - inset)
    photos = recipe["photos"]
    if not photos:
        return canvas, []
    if (recipe.get("measurement") or {}).get("mode") == "diagram":
        if position == "top":
            bottom = 850
        else:
            top = 520
    boxes = []
    for index, source in enumerate(photos):
        subject = photo(source, source["cropPercent"], assets)
        left, right = (138, CANVAS[0] - 138) if recipe.get("measurement") else (76, CANVAS[0] - 76)
        region_top, region_bottom = top, bottom
        if recipe.get("layoutStyle") == "side":
            boxes.append(place(canvas, subject, SIDE_PHOTO))
            continue
        if len(photos) == 2:
            left, right = ((56, 523), (557, 1024))[index]
        elif background:
            left, right, region_top = 160, CANVAS[0] - 160, max(top, 480)
        elif recipe.get("layoutStyle") in {"action", "environment"}:
            left, right = 44, CANVAS[0] - 44
        elif recipe.get("role") == "function":
            left, right = 155, CANVAS[0] - 155
            region_top += 140
        elif recipe.get("role") == "scene":
            right -= 125
            region_bottom -= 135
        elif recipe.get("purpose") == "alternate":
            left += 100
            region_bottom -= 125
        boxes.append(place(canvas, subject, (left, region_top, right, region_bottom)))
    return canvas, boxes


def point(box, x, y):
    return (round(box[0] + (box[2] - box[0]) * x / 100),
            round(box[1] + (box[3] - box[1]) * y / 100))


def text_panel(draw, center, text, font):
    bounds = draw.textbbox(center, text, font=font, anchor="mm")
    draw.rounded_rectangle((bounds[0] - 8, bounds[1] - 5, bounds[2] + 8, bounds[3] + 5),
                           radius=8, fill="#fffaf0")
    draw.text(center, text, font=font, anchor="mm", fill="#26382e")


def draw_diagram(draw, canvas, recipe, measurement, values, ink, font):
    pure = not recipe["photos"]
    width, height = (650, 490) if pure else (380, 135)
    shape = measurement["shape"]
    if shape == "cylinder":
        width, height = 310, 490
    if len(values) >= 2:
        scale = min(width / values[0], height / values[1])
        width, height = (max(1, round(scale * value)) for value in values[:2])
    if shape == "diameter":
        width = height = 460 if pure else 120
    center_x = canvas.width // 2
    if shape == "cylinder":
        center_x += 240
    elif shape == "box":
        center_x -= 55
    y = (canvas.height - height) // 2 + (70 if recipe["position"] == "top" else -70) if pure else (
        1000 if recipe["position"] == "top" else 285)
    left = center_x - width // 2
    box = (left, y, left + width, y + height)
    if shape == "diameter":
        draw.ellipse(box, outline=ink, width=3)
    elif shape != "line":
        draw.rectangle(box, outline=ink, width=3)
    segments = [(point(box, x0, y0), point(box, x1, y1))
                for x0, y0, x1, y1 in SCHEMATIC_AXES[shape]]
    if shape == "box":
        x0, y0, x1, y1 = box
        offset = min(145 if pure else 76, max(10, round(scale * values[2] / 2)))
        dx, dy = offset, -max(5, offset // 2)
        draw.line([(x0,y0),(x0+dx,y0+dy),(x1+dx,y0+dy),(x1+dx,y1+dy),(x1,y1)], fill=ink, width=3)
        draw.line([(x1,y0),(x1+dx,y0+dy)], fill=ink, width=3)
        segments.append(((x1, y1), (x1+dx, y1+dy)))
    if shape == "cylinder":
        diameter = width
        circle_x = 300 - diameter // 2
        mid_y = y + height // 2
        draw.ellipse((circle_x, mid_y-diameter//2, circle_x+diameter, mid_y-diameter//2+diameter), outline=ink, width=3)
        segments[0] = ((circle_x, mid_y), (circle_x+diameter, mid_y))
    if pure:
        note_y = 1160 if recipe["position"] == "top" else 235
    else:
        note_y = y - 70
    text_panel(draw, (canvas.width // 2, note_y), "Схема размеров", font)
    return box, segments


def draw_annotations(canvas, boxes, recipe, copy, font, *, edge_labels=False):
    draw = ImageDraw.Draw(canvas)
    ink = "#34473c" if recipe["tone"] == "light" else "#eee8d8"
    measurement = recipe.get("measurement")
    if measurement and measurement.get("mode") != "spec":
        labels, values = analysis.dimension_axes(analysis.dimension_copy_lines(copy)[0])
        diagram = measurement.get("mode") == "diagram"
        if diagram:
            box, segments = draw_diagram(draw, canvas, recipe, measurement, values, ink, font)
        else:
            box = boxes[0]
            segments = [(point(box, x0, y0), point(box, x1, y1))
                        for x0, y0, x1, y1 in measurement["endpoints"]]
        for index, ((start, end), text) in enumerate(zip(segments, labels, strict=True)):
            dx, dy = end[0] - start[0], end[1] - start[1]
            length = math.hypot(dx, dy)
            if not length:
                continue
            normal = (-dy / length, dx / length)
            outward = -1 if abs(dy) >= abs(dx) and start[0]+end[0] >= box[0]+box[2] else 1
            across = measurement["shape"] == "diameter" or (diagram and measurement["shape"] == "cylinder" and index == 0)
            shift = 0 if across else (42 if index < 2 else 82) * outward
            a, b = [(round(x + normal[0]*shift), round(y + normal[1]*shift)) for x, y in (start, end)]
            draw.line((start, a), fill=ink, width=2)
            draw.line((end, b), fill=ink, width=2)
            draw.line((a, b), fill=ink, width=4)
            for x, y in (a, b):
                draw.line((x - normal[0]*9, y - normal[1]*9, x + normal[0]*9, y + normal[1]*9), fill=ink, width=4)
            label_x = (a[0] + b[0]) // 2
            label_y = (a[1] + b[1]) // 2 + 24
            if edge_labels and abs(dy) > abs(dx):
                panel = Image.new("RGBA", (round(font.getlength(text)) + 24, font.size + 20))
                text_panel(ImageDraw.Draw(panel), (panel.width // 2, panel.height // 2), text, font)
                panel = panel.transpose(Image.Transpose.ROTATE_90)
                x = min(canvas.width - panel.width, max(0, label_x - panel.width // 2))
                y = min(canvas.height - panel.height, max(0, label_y - 24 - panel.height // 2))
                canvas.paste(panel, (x, y), panel)
                continue
            if diagram and not across and abs(dy) > abs(dx):
                label_x += -45 if a[0] < box[0] else 45
                label_y -= 24
            center = (min(canvas.width - 72, max(72, label_x)),
                      min(canvas.height - 36, max(36, label_y)))
            text_panel(draw, center, text, font)
    for index, label in enumerate(recipe.get("callouts", [])):
        target = point(boxes[0], *label["point"])
        center = (round((index + 1) * canvas.width / (len(recipe["callouts"]) + 1)),
                  min(canvas.height - 38, boxes[0][3] + 48))
        draw.line((target, center), fill=ink, width=3)
        draw.ellipse((target[0]-5, target[1]-5, target[0]+5, target[1]+5), fill=ink)
        text_panel(draw, center, label["text"], font)
    for box, text in zip(boxes, recipe.get("labels", [])):
        text_panel(draw, ((box[0]+box[2])//2, min(canvas.height-42, box[3]+40)), text, font)
    return canvas
