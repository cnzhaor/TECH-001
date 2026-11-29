"""Photo-led layouts for the four final listing cards (1080 × 1440)."""
from math import hypot

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .suite import CANVAS, approved_fact, crop_photo, dimensions_card, label

PAPER = "#faf5e9"
INK = "#273727"
PLUM = "#61334b"
CREAM = "#fffaf0"
REVIEWED_FLAT_BASE = "12704332457e07620c11c6e3039951eeafcde64bb0f27ca40352fbe40923ade9"


def lettering(draw, records, font, value, size, xy, facts, color=INK, max_width=948):
    """Fit reviewed Russian copy into its column, retaining the actual bounds."""
    while size > 32 and ImageFont.truetype(str(font), size).getlength(value) > max_width:
        size -= 1
    label(draw, records, font, value, size, xy, (0, 0, *CANVAS), facts, color=color)


def two_lines(text):
    words = text.split()
    if len(words) < 2:
        return [text]
    # Avoid leaving a short Russian preposition alone on the first line.
    cut = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
    return [" ".join(words[:cut]), " ".join(words[cut:])]


def hero(base, font, copy):
    image = ImageOps.contain(base, CANVAS, Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", CANVAS, image.getpixel((0, 0)))
    canvas.paste(image, ((CANVAS[0] - image.width) // 2, (CANVAS[1] - image.height) // 2))
    draw, records = ImageDraw.Draw(canvas), []
    for i, line in enumerate(two_lines(copy[0])):
        lettering(draw, records, font, line, 126, (58, 42 + i * 119), ["F01"])
    badge = ImageFont.truetype(str(font), 50)
    width = min(940, round(badge.getlength(copy[1])) + 68)
    draw.rounded_rectangle((58, 288, 58 + width, 368), radius=40, fill=PLUM)
    lettering(draw, records, font, copy[1], 50, (90, 308), ["F02"], CREAM, width - 64)
    return canvas, records


def paste_crop(canvas, fact, field, digest, crop, frame):
    photo, source = crop_photo(fact, field, digest, crop)
    x, y, right, bottom = frame
    canvas.paste(ImageOps.fit(photo, (right - x, bottom - y), Image.Resampling.LANCZOS), (x, y))
    return source | {"frame": frame}


def detail(facts, font, copy):
    fact = approved_fact(facts, "F04", "detail_visual")
    canvas = Image.new("RGB", CANVAS, PAPER)
    draw, records = ImageDraw.Draw(canvas), []
    field = "detailImages[18]"
    digest = "97f48f41acfcc32d0abb6911b26266e0a6112a38aa5b17fe1f4c63c221618ec3"
    sources = [
        paste_crop(canvas, fact, field, digest, (40, 510, 750, 841), (0, 300, 1080, 1016)),
        paste_crop(canvas, fact, field, digest, (30, 40, 330, 300), (58, 1065, 405, 1384)),
    ]
    for i, line in enumerate(two_lines(copy[0])):
        lettering(draw, records, font, line, 102, (58, 44 + i * 107), ["F04"])
    draw.rectangle((0, 922, 1080, 1015), fill=INK)
    lettering(draw, records, font, copy[1], 48, (60, 950), ["F04"], CREAM)
    for i, line in enumerate(two_lines("Край салфетки")):
        lettering(draw, records, font, line, 68, (452, 1130 + i * 74), ["F04"], PLUM, 560)
    return canvas, {"kind": "source_photo_crops", "factIds": ["F04"], "copy": records,
                    "sources": sources, "references": ["Ozon 4057875552 / 6", "CATCHMOP 499440403 / 13"]}


def scene(facts, font, copy):
    fact = approved_fact(facts, "F05", "scene")
    approved_fact(facts, "F05", "usage_copy")
    canvas = Image.new("RGB", CANVAS, INK)
    draw, records = ImageDraw.Draw(canvas), []
    source = paste_crop(canvas, fact, "detailImages[11]",
                        "1c9b203ddc15d99dc3611e071c7227d7adc14314c8bb06ea230ac156bfdd7cbe",
                        (29, 450, 760, 891), (0, 380, 1080, 1440))
    for i, line in enumerate(two_lines(copy[0])):
        lettering(draw, records, font, line, 104, (58, 68 + 119 * i), ["F05"], CREAM)
    return canvas, {"kind": "source_photo_crop", "factIds": ["F05"], "copy": records,
                    "sources": [source], "references": ["CATCHMOP 499440403 / 4"]}


def dimension_arrow(draw, start, end, value, font, records):
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = hypot(dx, dy)
    ux, uy = dx / length, dy / length
    draw.line((start, end), fill=PLUM, width=5)
    for (x, y), sign in ((start, 1), (end, -1)):
        px, py = x + 18 * ux * sign, y + 18 * uy * sign
        draw.polygon([(x, y), (px - 7 * uy, py + 7 * ux), (px + 7 * uy, py - 7 * ux)], fill=PLUM)
    cx, cy = (start[0] + end[0]) // 2, (start[1] + end[1]) // 2
    face = ImageFont.truetype(str(font), 42)
    w = round(face.getlength(value))
    draw.rounded_rectangle((cx - w//2 - 20, cy - 30, cx + w//2 + 20, cy + 30), radius=29, fill=CREAM)
    lettering(draw, records, font, value, 42, (cx - w//2, cy - 17), ["F03"], PLUM)


def measured_cloth(facts, font, copy, base, digest):
    # These guide endpoints were checked on this specific photographed pose.
    # A new generation has a different pose and uses the independent diagram.
    if digest != REVIEWED_FLAT_BASE:
        return dimensions_card(facts, font, copy)
    fact = approved_fact(facts, "F03", "dimension_card")
    v = fact["value"]
    w, h = v["width"], v["height"]
    if v["unit"] != "cm" or v["measurementSubject"] != "抹布本体" or copy[1] != f"{w} × {h} см":
        raise ValueError("尺寸分镜与商品本体的已核准数值不符")
    canvas = base.resize(CANVAS, Image.Resampling.LANCZOS)
    draw, records = ImageDraw.Draw(canvas), []
    lettering(draw, records, font, copy[0], 60, (60, 57), ["F03"])
    lettering(draw, records, font, copy[1], 145, (54, 146), ["F03"], PLUM)
    guides = [((28, 878), (710, 1280)), ((775, 1263), (1060, 713))]
    for (start, end), length in zip(guides, (w, h)):
        dimension_arrow(draw, start, end, f"{length} см", font, records)
    return canvas, {"kind": "dimension_overlay", "factIds": ["F03"], "copy": records,
                    "baseSha256": digest, "guides": guides,
                    "sources": [{"path": e["path"], **({"sha256": e["sha256"]} if "sha256" in e else {})}
                                for e in fact["evidence"]], "references": ["Ozon 4057875552 / 4"]}
