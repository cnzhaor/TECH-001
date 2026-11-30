"""Render the pilot SKU's Russian listing set from archived evidence."""

import argparse
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .collect import atomic, save_json, sha
from .hero import DEFAULT_FACTS, font_path, local_preview, plan_for, reference, render


DEFAULT_OUTPUT = Path("outputs/1018002071801/6194052738830/suite")
CANVAS = (1080, 1440)
INK = "#253627"
MUTED = "#53664c"


def approved_fact(facts, fact_id, allowed_use):
    sku = facts["selectedSku"]["skuId"]
    for fact in facts["facts"]:
        if (fact["id"] == fact_id and fact["skuId"] == sku
                and fact["status"] == "confirmed" and allowed_use in fact["allowedUses"]):
            return fact
    raise ValueError(f"{fact_id} 缺少当前 SKU 的已核验证据，不能用于 {allowed_use}")


def crop_photo(fact, source_path, expected_sha, crop):
    evidence = next((item for item in fact["evidence"] if item["path"] == source_path), None)
    if not evidence or evidence["sha256"] != expected_sha:
        raise ValueError(f"{source_path} 与已核对裁切所用的素材版本不同")
    raw = Path(evidence["file"]).read_bytes()
    if sha(raw) != expected_sha:
        raise ValueError(f"{source_path} 的文件哈希与事实表不一致")
    with Image.open(io.BytesIO(raw)) as source:
        x0, y0, x1, y1 = crop
        if not (0 <= x0 < x1 <= source.width and 0 <= y0 < y1 <= source.height):
            raise ValueError(f"{source_path} 的裁切框超出源图")
        photo = source.convert("RGB").crop(crop)
    return photo, {"path": source_path, "sha256": expected_sha, "crop": crop}


def card():
    canvas = Image.new("RGB", CANVAS)
    draw = ImageDraw.Draw(canvas)
    top, bottom = (249, 247, 239), (228, 235, 215)
    for y in range(CANVAS[1]):
        ratio = y / (CANVAS[1] - 1)
        color = tuple(round(a + (b - a) * ratio) for a, b in zip(top, bottom))
        draw.line((0, y, CANVAS[0] - 1, y), fill=color)
    return canvas, draw


def label(draw, placements, font_file, text, size, position, area, fact_ids, *, color=INK):
    font = ImageFont.truetype(str(font_file), size)
    bounds = draw.textbbox(position, text, font=font, anchor="lt")
    if not (area[0] <= bounds[0] < bounds[2] <= area[2]
            and area[1] <= bounds[1] < bounds[3] <= area[3]):
        raise ValueError(f"俄语文字超出卡片版心 {text!r}")
    draw.text(position, text, font=font, anchor="lt", fill=color)
    placements.append({"text": text, "bounds": bounds, "factIds": fact_ids})


def panel(canvas, photo, box):
    width, height = box[2] - box[0], box[3] - box[1]
    scaled = ImageOps.fit(photo, (width, height), Image.Resampling.LANCZOS)
    mask = Image.new("L", scaled.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=30, fill=255)
    canvas.paste(scaled, box[:2], mask)


def png_bytes(canvas):
    memory = io.BytesIO()
    canvas.save(memory, "PNG")
    return memory.getvalue()


def detail_card(facts, font, copy=None):
    fact = approved_fact(facts, "F04", "detail_visual")
    canvas, draw = card()
    text, sources = [], []
    label(draw, text, font, copy[0] if copy else "Фактура ткани", 66, (76, 110), (76, 90, 1004, 210), ["F04"])
    regions = (
        ((40, 38, 750, 370), (76, 235, 1004, 670), "Край салфетки", 699),
        ((40, 510, 750, 841), (76, 789, 1004, 1224), "Ворсистая поверхность", 1253),
    )
    for crop, box, caption, y in regions:
        photo, source = crop_photo(fact, "detailImages[18]",
                                  "97f48f41acfcc32d0abb6911b26266e0a6112a38aa5b17fe1f4c63c221618ec3",
                                  crop)
        panel(canvas, photo, box)
        label(draw, text, font, copy[1] if copy and y == 1253 else caption, 38, (76, y), (76, y, 1004, y + 72), ["F04"], color=MUTED)
        sources.append(source | {"frame": box})
    return canvas, {"kind": "source_photo_crops", "factIds": ["F04"],
                    "references": ["Ozon 4057875552 / 6", "CATCHMOP 499440403 / 13"],
                    "copy": text, "sources": sources}


def dimensions_card(facts, font, copy=None):
    fact = approved_fact(facts, "F03", "dimension_card")
    dimensions = fact["value"]
    width, height = dimensions["width"], dimensions["height"]
    if (dimensions["unit"], dimensions["measurementSubject"], width, height) != ("cm", "抹布本体", 25, 25):
        raise ValueError("尺寸卡模板需要 25 × 25 cm 的抹布本体证据")
    canvas, draw = card()
    text = []
    if copy and copy[1] != f"{width} × {height} см":
        raise ValueError("分镜尺寸与本体尺寸不符")
    label(draw, text, font, copy[0] if copy else "Размер салфетки", 66, (76, 110), (76, 90, 1004, 210), ["F03"])
    label(draw, text, font, f"{width} × {height} см", 45, (76, 211), (76, 204, 1004, 280), ["F03"], color=MUTED)
    x0, y0, x1, y1 = 188, 443, 778, 1033
    draw.rounded_rectangle((x0, y0, x1, y1), radius=16, fill="#d6e3c6", outline=MUTED, width=4)
    draw.rounded_rectangle((x0 + 16, y0 + 16, x1 - 16, y1 - 16), radius=11, outline="#adc19d", width=2)
    x_guide, y_guide = x1 + 65, y1 + 65
    for x in (x0, x1):
        draw.line((x, y1 + 15, x, y_guide + 15), fill=MUTED, width=3)
    for y in (y0, y1):
        draw.line((x1 + 15, y, x_guide + 15, y), fill=MUTED, width=3)
    draw.line((x0, y_guide, x1, y_guide), fill=MUTED, width=4)
    draw.line((x_guide, y0, x_guide, y1), fill=MUTED, width=4)
    draw.polygon(((x0, y_guide), (x0 + 20, y_guide - 8), (x0 + 20, y_guide + 8)), fill=MUTED)
    draw.polygon(((x1, y_guide), (x1 - 20, y_guide - 8), (x1 - 20, y_guide + 8)), fill=MUTED)
    draw.polygon(((x_guide, y0), (x_guide - 8, y0 + 20), (x_guide + 8, y0 + 20)), fill=MUTED)
    draw.polygon(((x_guide, y1), (x_guide - 8, y1 - 20), (x_guide + 8, y1 - 20)), fill=MUTED)
    horizontal_text = f"{width} см"
    horizontal_font = ImageFont.truetype(str(font), 37)
    left = round((x0 + x1 - horizontal_font.getlength(horizontal_text)) / 2)
    label(draw, text, font, horizontal_text, 37, (left, y_guide + 29),
          (x0, y_guide + 25, x1, 1200), ["F03"])
    label(draw, text, font, f"{height} см", 37, (x_guide + 25, (y0 + y1) // 2 - 18),
          (x_guide + 24, y0, 1004, y1), ["F03"])
    label(draw, text, font, "Схема размера", 32, (76, 1305), (76, 1295, 1004, 1365), [], color=MUTED)
    return canvas, {"kind": "dimension_diagram", "factIds": ["F03"],
                    "references": ["Ozon 4057875552 / 4"], "copy": text,
                    "sources": [{"path": item["path"], **({"sha256": item["sha256"]} if "sha256" in item else {})}
                                for item in fact["evidence"]]}


def scene_card(facts, font, copy=None):
    fact = approved_fact(facts, "F05", "scene")
    approved_fact(facts, "F05", "usage_copy")
    photo, source = crop_photo(fact, "detailImages[11]",
                               "1c9b203ddc15d99dc3611e071c7227d7adc14314c8bb06ea230ac156bfdd7cbe",
                               (29, 450, 760, 891))
    canvas, draw = card()
    text = []
    label(draw, text, font, copy[0] if copy else "Для мытья посуды", 62 if copy else 66, (79, 110), (76, 90, 1004, 210), ["F05"])
    if not copy:
        label(draw, text, font, "Стеклянная посуда", 38, (76, 210), (76, 204, 1004, 280), ["F05"], color=MUTED)
    frame = (76, 325, 1004, 1135)
    draw.rounded_rectangle((55, 303, 1025, 1157), radius=43, fill="#edf0e2",
                           outline="#dce6cf", width=2)
    panel(canvas, photo, frame)
    return canvas, {"kind": "source_photo_crop", "factIds": ["F05"],
                    "references": ["CATCHMOP 499440403 / 4"], "copy": text,
                    "sources": [source | {"frame": frame}]}


def make_suite(facts_path, output, font_override=None):
    facts = json.loads(facts_path.read_bytes())
    font = font_path("Arial Bold.ttf", font_override)
    reference_item, raw = reference(facts)
    hero_plan = plan_for(facts, reference_item)
    for copy in hero_plan["copy"]:
        for fact_id in copy["factIds"]:
            approved_fact(facts, fact_id, "hero_copy")
    cards = [("02-detail.png", *detail_card(facts, font)),
             ("03-dimensions.png", *dimensions_card(facts, font)),
             ("04-dishes.png", *scene_card(facts, font))]

    with TemporaryDirectory(prefix="tech001-hero-") as tmp:
        work = Path(tmp)
        local_preview(hero_plan, raw, work)
        render(hero_plan, work, {"HERO_FONT": str(font)})
        hero_image = (work / "hero.png").read_bytes()
        hero_copy = json.loads((work / "render.json").read_bytes())["placements"]
    with Image.open(io.BytesIO(hero_image)) as image:
        hero = image.copy()

    hero_fact_ids = sorted({fact_id for copy in hero_copy for fact_id in copy["factIds"]})
    hero_record = {"kind": "local_reference_composite", "stage": "preview", "factIds": hero_fact_ids,
                   "copy": hero_copy, "references": ["Ozon 4057875552 / 1"],
                   "sources": [{"path": reference_item["path"], "sha256": reference_item["sha256"]}]}
    frames = [("01-hero-preview.png", hero, hero_record), *cards]
    write_frames(output, facts, font, frames, hero_image)


def write_frames(output, facts, font, frames, hero_image=None, **metadata):
    columns = 3 if len(frames) > 4 else min(len(frames), 4)
    rows = (len(frames) + columns - 1) // columns
    overview = Image.new("RGB", (columns * 288 + 20, rows * 378 + 22), "#dbe4d2")
    records = []
    for index, (filename, canvas, record) in enumerate(frames):
        encoded = hero_image if index == 0 and hero_image is not None else png_bytes(canvas)
        atomic(output / filename, encoded)
        thumb = canvas.resize((270, 360), Image.Resampling.LANCZOS)
        overview.paste(thumb, (20 + (index % columns) * 288, 20 + (index // columns) * 378))
        records.append(record | {"file": filename, "width": CANVAS[0], "height": CANVAS[1],
                                 "sha256": sha(encoded)})
    atomic(output / "overview.png", png_bytes(overview))
    save_json(output / "suite-manifest.json", {"schemaVersion": 1, "offerId": facts["offerId"],
              "skuId": facts["selectedSku"]["skuId"],
              **({"font": font.name, "fontSha256": sha(font.read_bytes())} if font else {}),
              "cards": records, **metadata})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--facts", type=Path, default=DEFAULT_FACTS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--font", help="西里尔字体文件")
    args = parser.parse_args()
    make_suite(args.facts, args.out, args.font)
    print(f"套图保存至 {args.out.resolve()}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        raise SystemExit(str(error)) from None
