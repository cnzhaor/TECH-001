"""Render the reviewed SKU reference generation and the three evidence-based cards."""
import argparse
import io
import json
from pathlib import Path

from PIL import Image

from .collect import sha
from .hero import DEFAULT_FACTS, font_path, reference
from .product_analysis import PILOT, approved, validate_plan
from .reference_hero import OUT, reviewed_content
from . import listing_layout
from .suite import approved_fact, png_bytes, write_frames

FINAL = PILOT.parent / "suite-final"


def make_final(output, override=None):
    render_run(PILOT.parent, output, override)


def render_run(run_dir, output, override=None, facts_path=DEFAULT_FACTS):
    analysis = run_dir / "analysis"
    generation = run_dir / OUT.name
    board_raw = (analysis / "storyboard.json").read_bytes()
    board = json.loads(board_raw)
    review = analysis / "review.json"
    selected, confirmed = approved(analysis, review)
    facts = json.loads(facts_path.read_bytes())
    ref, _ = reference(facts)
    if (board["stage"] != "reviewed" or board["reviewSha256"] != sha(review.read_bytes())
            or board["skuId"] != selected["skuId"] or board["skuId"] != facts["selectedSku"]["skuId"]
            or board["offerId"] != selected["offerId"] or board["offerId"] != facts["offerId"]):
        raise ValueError("分镜与 SKU 核验记录不符")
    validate_plan(board["cards"], confirmed)
    result = json.loads((generation / "result.json").read_bytes())
    qa = json.loads((generation / "review.json").read_bytes())
    base = (generation / result["file"]).read_bytes()
    # The submitted v1 sample used the SKU image alone. Validate both images for later runs.
    images = result["request"]["image"]
    expected_images = [ref["url"]] if len(images) == 1 else reviewed_content(analysis, facts_path)["image"]
    if (result["state"] != "delivered" or result["sha256"] != sha(base)
            or qa["acceptedBaseSha256"] != sha(base) or qa["referenceSha256"] != ref["sha256"]
            or images != expected_images or qa["storyboardSha256"] != sha(board_raw)):
        raise ValueError("正式底图与目检通过的版本不符")
    lines = [card["copyRu"].splitlines() for card in board["cards"]]
    if list(map(len, lines)) != [2, 2, 2, 1]:
        raise ValueError("分镜文字行数与套图版式不符")
    font = font_path("Arial Bold.ttf", override)
    for key in ("F01", "F02"):
        approved_fact(facts, key, "hero_copy")
    with Image.open(io.BytesIO(base)) as image:
        backdrop = image.convert("RGB")
    hero, placements = listing_layout.hero(backdrop, font, lines[0])
    encoded = png_bytes(hero)
    frames = [
        ("01-hero.png", hero, {"kind": "reference_guided_generation", "factIds": ["F01", "F02"],
                               "copy": placements, "baseSha256": sha(base),
                               "sources": [{"path": ref["path"], "sha256": ref["sha256"]}],
                               "references": ["Ozon 4057875552 / 1"]}),
        ("02-detail.png", *listing_layout.detail(facts, font, lines[1])),
        ("03-dimensions.png", *listing_layout.measured_cloth(facts, font, lines[2], backdrop, result["sha256"])),
        ("04-dishes.png", *listing_layout.scene(facts, font, lines[3]))]
    write_frames(output, facts, font, frames, encoded, stage="final", storyboardSha256=sha(board_raw))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, default=PILOT.parent)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--font")
    parser.add_argument("--facts", type=Path, default=DEFAULT_FACTS)
    args = parser.parse_args()
    output = args.out or args.run_dir / FINAL.name
    render_run(args.run_dir, output, args.font, args.facts)
    print(f"已用审核过的底图排版四张图。本次总览：{(output / 'overview.png').resolve()}")
