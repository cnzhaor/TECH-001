"""Photo-led layouts for the four final listing cards (1080 × 1440)."""
from math import hypot

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .suite import CANVAS, approved_fact, crop_photo, dimensions_card, label, panel

PAPER = "#faf5e9"
INK = "#273727"
PLUM = "#61334b"
CREAM = "#fffaf0"
REVIEWED_FLAT_BASE = "12704332457e07620c11c6e3039951eeafcde64bb0f27ca40352fbe40923ade9"
# Photo-only areas in source pixels, keyed by asset hash so different ads cannot inherit these crops.
PHOTO_REGIONS = {
    "97f48f41acfcc32d0abb6911b26266e0a6112a38aa5b17fe1f4c63c221618ec3":
        ((40, 38, 750, 370), (40, 510, 750, 841)),
    "1c9b203ddc15d99dc3611e071c7227d7adc14314c8bb06ea230ac156bfdd7cbe":
        ((29, 450, 760, 891), (29, 960, 760, 1370)),
    "530eca8a5857e50156e7e6238c4033f1dca5dc485191aee37543551427ea04ce":
        ((30, 480, 760, 1400),),
}


def photo_regions(digest, size, crop=None, *, use_archived_regions=True):
    width, height = size
    regions = PHOTO_REGIONS.get(digest) if use_archived_regions else None
    regions = regions or ((0, 0, width, height),)
    if not crop:
        return regions
    left, top, right, bottom = (edge * size[i % 2] // 100 for i, edge in enumerate(crop))
    intersections = []
    for x0, y0, x1, y1 in regions:
        box = max(left, x0), max(top, y0), min(right, x1), min(bottom, y1)
        if box[2] - box[0] >= max(1, width // 20) and box[3] - box[1] >= max(1, height // 20):
            intersections.append(box)
    # Recover old edits that selected the text outside the verified photo areas.
    return tuple(intersections) or regions


def lettering(draw, records, font, value, size, xy, facts, color=INK, max_width=948):
    """Fit reviewed Russian copy into its column, retaining the actual bounds."""
    length = ImageFont.truetype(str(font), size).getlength(value)
    if length > max_width:
        size = max(1, int(size * max_width / length))
    label(draw, records, font, value, size, xy, (0, 0, *CANVAS), facts, color=color)


def two_lines(text):
    words = text.split()
    if len(words) < 2:
        return [text]
    # Avoid leaving a short Russian preposition alone on the first line.
    cut = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
    return [" ".join(words[:cut]), " ".join(words[cut:])]


def browser_hero(base, font, copy, fact_keys):
    image = ImageOps.contain(base, CANVAS, Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", CANVAS, image.getpixel((0, 0)))
    canvas.paste(image, ((1080 - image.width) // 2, (1440 - image.height) // 2))
    tint = Image.new("L", (1, 354))
    tint.putdata([round(215 * (1 - y / 354) ** 1.45) for y in range(354)])
    canvas.paste("#f0f2df", (0, 0, 1080, 354), tint.resize((1080, 354)))
    draw, records = ImageDraw.Draw(canvas), []
    face = ImageFont.truetype(str(font), 120)
    title = two_lines(copy[0]) if face.getlength(copy[0]) > 960 else copy[:1]
    title_size = 110 if len(copy) == 3 else 120
    spacing = 96 if len(copy) == 3 else 109
    for i, line in enumerate(title):
        lettering(draw, records, font, line, title_size, (58, 41 + i * spacing), fact_keys, max_width=960)
    y = 41 + len(title) * spacing + 12
    for line in copy[1:]:
        face = ImageFont.truetype(str(font), 44)
        width = min(964, round(face.getlength(line)) + 62)
        draw.rounded_rectangle((60, y, 60 + width, y + 49), radius=25, fill=PLUM)
        lettering(draw, records, font, line, 40, (90, y + 4), fact_keys, CREAM, width - 60)
        y += 53
    return canvas, records


def browser_photo(role, source, regions, font, copy, fact_keys, background=None):
    dark = background == "dark" if background else role in {"selling_point", "scene"}
    canvas = Image.new("RGB", CANVAS, INK if dark else PAPER)
    draw, records = ImageDraw.Draw(canvas), []
    color = CREAM if dark else INK
    lettering(draw, records, font, copy[0], 96, (58, 66), fact_keys, color)
    for i, line in enumerate(copy[1:]):
        lettering(draw, records, font, line, 50, (60, 173 + i * 66), fact_keys,
                  "#dce5cc" if dark else PLUM)
    top = 270 if len(copy) < 3 else 326
    if len(regions) == 1:
        photo = ImageOps.contain(source.crop(regions[0]), (964, 1380 - top), Image.Resampling.LANCZOS)
        x, y = (1080 - photo.width) // 2, (top + 1380 - photo.height) // 2
        boxes = [(x, y, x + photo.width, y + photo.height)]
    else:
        middle = (top + 1380) // 2
        boxes = [(58, top, 1022, middle - 10), (58, middle + 10, 1022, 1380)]
    for region, box in zip(regions, boxes):
        panel(canvas, source.crop(region), box)
    return canvas, records, boxes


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


def dimension_arrow(draw, start, end, value, font, records, fact_keys=("F03",)):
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
    lettering(draw, records, font, value, 42, (cx - w//2, cy - 17), fact_keys, PLUM)


def browser_dimensions(photo, font, copy, fact_keys, primary, labels, lengths, *, diagram=False):
    canvas = Image.new("RGB", CANVAS, PAPER)
    draw, records = ImageDraw.Draw(canvas), []
    lettering(draw, records, font, primary, 138, (54, 64), fact_keys, PLUM, max_width=972)
    notes = copy.copy()
    notes.remove(primary)
    for i, line in enumerate(notes):
        lettering(draw, records, font, line, 49, (62, 220 + i * 64), fact_keys)
    if photo is not None:
        height = 480 if diagram else 1012
        image = ImageOps.contain(photo, (968, height), Image.Resampling.LANCZOS)
        x, y = (1080 - image.width) // 2, 348 + (height - image.height) // 2
        frame = (x, y, x + image.width, y + image.height)
        canvas.paste(image, (x, y))
        if not diagram:
            return canvas, records, [], frame

    # Draw measured spans independently of the product's appearance and pose.
    longest = max(lengths)
    span = 360 if diagram else 720
    center_y = 1090 if diagram else 820
    spans = [max(1, round(span * float(length / longest))) if longest else 1 for length in lengths]
    if len(spans) == 2:
        width, height = spans
        x, y = (1040 - width) // 2, center_y - height // 2
        draw.rectangle((x, y, x + width, y + height), fill="#e7eada", outline=INK, width=4)
        guides = [((x, y + height + 64), (x + width, y + height + 64)),
                  ((x + width + 64, y), (x + width + 64, y + height))]
    else:
        guides = [((168, center_y + (2*i - len(spans) + 1)*100),
                   (168 + span, center_y + (2*i - len(spans) + 1)*100)) for i, span in enumerate(spans)]
    for guide, value in zip(guides, labels, strict=True):
        dimension_arrow(draw, *guide, value, font, records, fact_keys)
    return canvas, records, guides, None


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
