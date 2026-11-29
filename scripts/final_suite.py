"""Render the reviewed SKU reference generation and the three evidence-based cards."""
import argparse
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image

from .collect import sha
from .hero import DEFAULT_FACTS, font_path, reference, render
from .product_analysis import PILOT, approved, validate_plan
from .reference_hero import OUT
from .suite import approved_fact, detail_card, dimensions_card, scene_card, write_frames

FINAL = PILOT.parent / "suite-final"


def make_final(output, override=None):
    board_raw = (PILOT / "storyboard.json").read_bytes()
    board = json.loads(board_raw)
    review = PILOT / "review.json"
    selected, confirmed = approved(PILOT, review)
    facts = json.loads(DEFAULT_FACTS.read_bytes())
    ref, _ = reference(facts)
    if (board["stage"] != "reviewed" or board["reviewSha256"] != sha(review.read_bytes())
            or board["skuId"] != selected["skuId"] or board["skuId"] != facts["selectedSku"]["skuId"]
            or board["offerId"] != facts["offerId"]):
        raise ValueError("分镜与 SKU 核验记录不符")
    validate_plan(board["cards"], confirmed)
    result = json.loads((OUT / "result.json").read_bytes())
    qa = json.loads((OUT / "review.json").read_bytes())
    base = (OUT / result["file"]).read_bytes()
    if (result["state"] != "delivered" or result["sha256"] != sha(base)
            or qa["acceptedBaseSha256"] != sha(base) or qa["referenceSha256"] != ref["sha256"]
            or result["request"]["image"] != [ref["url"]] or qa["storyboardSha256"] != sha(board_raw)):
        raise ValueError("正式底图与目检通过的版本不符")
    lines = [card["copyRu"].splitlines() for card in board["cards"]]
    if list(map(len, lines)) != [2, 2, 2, 1]:
        raise ValueError("分镜文字行数与套图版式不符")
    font = font_path("Arial Bold.ttf", override)
    for key in ("F01", "F02"):
        approved_fact(facts, key, "hero_copy")
    plan = {"canvas": {"width": 1080, "height": 1440}, "copy": [
        {"text": value, "factIds": [key]} for value, key in zip(lines[0], ["F01", "F02"])]}
    with TemporaryDirectory() as folder:
        work = Path(folder)
        (work / "background.png").write_bytes(base)
        render(plan, work, {"HERO_FONT": str(font)})
        encoded = (work / "hero.png").read_bytes()
        placements = json.loads((work / "render.json").read_bytes())["placements"]
    with Image.open(io.BytesIO(encoded)) as image:
        hero = image.copy()
    frames = [
        ("01-hero.png", hero, {"kind": "reference_guided_generation", "factIds": ["F01", "F02"],
                               "copy": placements, "baseSha256": sha(base),
                               "sources": [{"path": ref["path"], "sha256": ref["sha256"]}],
                               "references": ["Ozon 4057875552 / 1"]}),
        ("02-detail.png", *detail_card(facts, font, lines[1])),
        ("03-dimensions.png", *dimensions_card(facts, font, lines[2])),
        ("04-dishes.png", *scene_card(facts, font, lines[3]))]
    write_frames(output, facts, font, frames, encoded, stage="final", storyboardSha256=sha(board_raw))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=FINAL)
    parser.add_argument("--font")
    args = parser.parse_args()
    make_final(args.out, args.font)
