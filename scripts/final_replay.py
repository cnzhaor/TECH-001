"""Rebuild the released pilot in an empty directory using only the supplied offline inputs."""
import argparse
import json
import platform
import re
import shutil
import socket
import sys
from argparse import Namespace
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import PIL

from .collect import ingest, products_from, save_json, select, sha
from .final_suite import FINAL, make_final
from .hero import DEFAULT_FACTS, font_path
from .product_analysis import PILOT, candidates, storyboard
from .reference_hero import OUT

SAMPLE = Path("samples/1688")
CACHE = ("vision-run.json", "planner-run.json", "review.json", "storyboard-review.json")
INTERMEDIATE = ("input.json", "source-sheet.jpg", "candidates.json", "storyboard.json")
OUTPUTS = ("01-hero.png", "02-detail.png", "03-dimensions.png", "04-dishes.png",
           "overview.png", "suite-manifest.json")


def rebuild(repo, font):
    raw = (repo / SAMPLE / "export.json").read_bytes()
    facts = json.loads((repo / DEFAULT_FACTS).read_bytes())
    if sha(raw) != facts["rawSha256"]:
        raise ValueError("采集导出与正式样例版本不同")
    _, product = select([(str(p["offerId"]), p) for p in products_from(raw)], facts["offerId"], "商品")
    assets = json.loads((repo / SAMPLE / "manifest.json").read_bytes())["assets"]
    entries = {a["url"]: a for a in assets}
    reads = 0

    def load(url, _offer):
        nonlocal reads
        item = entries[url]
        file = item["file"]
        if not re.fullmatch(r"images/[0-9a-f]{64}\.[a-z0-9]+", file):
            raise ValueError("素材路径无效")
        data = (repo / SAMPLE / file).read_bytes()
        if sha(data) != item["sha256"]:
            raise ValueError("素材字节校验失败")
        reads += 1
        return data

    manifest, cold = ingest(raw, product, "all", None, None, Path("data/collected"),
                            loader=load, all_skus=True)
    cold_reads = reads
    _, warm = ingest(raw, product, "all", None, None, Path("data/collected"), loader=load, all_skus=True)
    if (cold != warm or cold["status"] != "ready" or reads != cold_reads or cold_reads != cold["total"]
            or manifest.read_bytes() != (repo / SAMPLE / "manifest.json").read_bytes()):
        raise ValueError("全规格采集回放失败")
    for file in (DEFAULT_FACTS, *(PILOT / name for name in CACHE),
                 OUT / "result.json", OUT / "review.json", OUT / "hero-base.png"):
        file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo / file, file)
    candidates(Namespace(raw=Path(facts["rawFile"]), manifest=manifest, sku=facts["selectedSku"]["skuId"],
                         details=[20, 18, 11, 14, 15], out=PILOT))
    storyboard(Namespace(out=PILOT, review=PILOT / "review.json"))
    make_final(FINAL, str(font))
    hashes = {}
    for folder, names in ((PILOT, INTERMEDIATE), (FINAL, OUTPUTS)):
        for name in names:
            path = folder / name
            digest = sha(path.read_bytes())
            if digest != sha((repo / path).read_bytes()):
                raise ValueError(f"正式基线与重建结果不同 {name}")
            hashes[name] = digest
    return {"stage": "final", "offerId": facts["offerId"], "skuId": facts["selectedSku"]["skuId"],
            "rawSha256": sha(raw), "coldArchiveReads": cold_reads, "warmArchiveReads": reads - cold_reads,
            "python": platform.python_version(), "pillow": PIL.__version__, "venv": sys.prefix != sys.base_prefix,
            "platform": platform.system() + "-" + platform.machine(), "network": "blocked",
            "font": font.name, "fontSha256": sha(font.read_bytes()), "verifiedFiles": hashes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    repo = Path.cwd()
    font_name = "Arial Bold.ttf"
    font = font_path(font_name, args.font).resolve()
    target = json.loads((FINAL / "suite-manifest.json").read_bytes())
    if sha(font.read_bytes()) != target["fontSha256"]:
        raise ValueError("逐字节校验需要与清单一致的 Arial Bold.ttf，请使用 --font 指定")
    with TemporaryDirectory(prefix="tech001-final-") as tmp, chdir(tmp), \
         patch.object(socket, "socket", side_effect=RuntimeError("offline replay")):
        if font.name != font_name:
            local_font = Path(tmp) / font_name
            shutil.copyfile(font, local_font)
            font = local_font
        report = rebuild(repo, font)
    if args.report:
        save_json(args.report, report)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
