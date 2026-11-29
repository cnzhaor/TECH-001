"""Rebuild the pilot from a raw export and a read-only archive of its source photos."""
import argparse
import json
import platform
import re
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory

import PIL

from .collect import ingest, products_from, save_json, select, sha, variants
from .hero import DEFAULT_FACTS, font_path, local_preview, plan_for, reference, render
from .suite import DEFAULT_OUTPUT, make_suite


def replay(raw_path, archive, font):
    facts_path = DEFAULT_FACTS.resolve()
    baseline = DEFAULT_OUTPUT.resolve()
    facts = json.loads(facts_path.read_bytes())
    raw = raw_path.read_bytes()
    if sha(raw) != facts["rawSha256"]:
        raise ValueError("原始导出与已验收的事实表版本不同")
    offer, sku_id = facts["offerId"], facts["selectedSku"]["skuId"]
    _, product = select([(str(p["offerId"]), p) for p in products_from(raw)], offer, "商品")
    archive = archive.resolve()
    source = json.loads(archive.read_bytes())
    entries = {a["url"]: a for a in source["assets"] if a["status"] == "ready"}
    reads = 0

    def load(url, _offer):
        nonlocal reads
        reads += 1
        entry = entries.get(url)
        if not entry or not re.fullmatch(r"images/[a-f0-9]{64}\.[a-z0-9]+", entry["file"]):
            raise ValueError("归档缺少有效的素材记录")
        path = (archive.parent / entry["file"]).resolve()
        if not path.is_relative_to(archive.parent):
            raise ValueError("素材文件不在归档目录")
        data = path.read_bytes()
        if sha(data) != entry["sha256"]:
            raise ValueError("归档素材校验失败")
        return data

    hashes = {}
    collections = {}
    with TemporaryDirectory(prefix="tech001-replay-") as directory, chdir(directory):
        for scope, selection, expected_manifest in (
            ("all-skus", ("all", None, None), facts["sourceManifest"]),
            ("selected-sku", select(variants(product), sku_id, "SKU"), facts["selectedSku"]["snapshotManifest"]),
        ):
            def collect():
                return ingest(raw, product, *selection, Path("data/collected"), loader=load,
                              all_skus=scope == "all-skus")

            start = reads
            manifest, cold = collect()
            cold_reads = reads - start
            _, warm = collect()
            if (cold["status"] != "ready" or cold != warm or cold_reads != cold["total"]
                    or reads != start + cold_reads or manifest != Path(expected_manifest)):
                raise ValueError(f"{scope} 冷暖回放失败")
            collections[scope] = {"ready": cold["ready"], "total": cold["total"],
                                  "coldArchiveReads": cold_reads, "warmArchiveReads": 0}
        if Path(facts["rawFile"]).read_bytes() != raw or Path(facts["sourceManifest"]).read_bytes() != archive.read_bytes():
            raise ValueError("归档原文或重建的全规格清单不一致")

        hero = Path("hero")
        item, photo = reference(facts)
        plan = plan_for(facts, item)
        save_json(hero / "plan.json", plan)
        local_preview(plan, photo, hero / "local-preview")
        render(plan, hero / "local-preview", {"HERO_FONT": str(font)})
        make_suite(facts_path, Path("suite"), str(font))
        for folder, expected in ((hero, baseline.parent / "hero/regression-sunburst"),
                                 (Path("suite"), baseline)):
            files = (["plan.json", *["local-preview/" + name for name in
                     ("background.png", "hero.png", "preview.png", "source.json", "render.json")]]
                     if folder == hero else ["01-hero-preview.png", "02-detail.png", "03-dimensions.png",
                     "04-dishes.png", "overview.png", "suite-manifest.json"])
            for name in files:
                actual = (folder / name).read_bytes()
                if actual != (expected / name).read_bytes():
                    raise ValueError(f"{folder / name} 与基线不同")
                hashes[str(folder / name)] = sha(actual)
    return {"stage": "offline-preview", "offerId": offer, "skuId": sku_id, "rawSha256": sha(raw),
            "python": platform.python_version(), "pillow": PIL.__version__, "font": font.name,
            "fontSha256": sha(font.read_bytes()), "collections": collections, "matchingFiles": hashes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("--archive-manifest", type=Path, required=True)
    parser.add_argument("--font")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    result = replay(args.raw, args.archive_manifest, font_path("Arial Bold.ttf", args.font).resolve())
    if args.report:
        save_json(args.report, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
