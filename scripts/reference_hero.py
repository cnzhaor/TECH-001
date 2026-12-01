"""Submit one reference-guided pilot hero, then only recover the same operation."""
import argparse
import json
import os
from contextlib import contextmanager
from pathlib import Path

from .collect import image_url, sha
from .hero import DEFAULT_FACTS, reference
from .nerv import read_env
from .image_smoke import image_parameters, run
from .product_analysis import PILOT, approved, validate_plan
from .suite import approved_fact

OUT = PILOT.parent / "reference-generation"
PRIVATE = Path(".local/image-api") / "6194052738830-reference"


def reviewed_content(analysis, facts_path):
    facts = json.loads(facts_path.read_bytes())
    item, raw = reference(facts)
    board = json.loads((analysis / "storyboard.json").read_bytes())
    review = analysis / "review.json"
    selected, confirmed = approved(analysis, review)
    if (board["stage"] != "reviewed" or board["reviewSha256"] != sha(review.read_bytes())
            or board["offerId"] != selected["offerId"] or board["offerId"] != facts["offerId"]
            or board["skuId"] != selected["skuId"] or board["skuId"] != facts["selectedSku"]["skuId"]
            or item["path"] not in board["cards"][0]["sourceFields"]):
        raise ValueError("参考图与已核准分镜不符")
    validate_plan(board["cards"], confirmed)
    url = image_url(item["url"])
    if not url.startswith("https://") or sha(raw) != item["sha256"]:
        raise ValueError("参考图校验失败")
    hero = board["cards"][0]
    packet = json.loads((analysis / "input.json").read_bytes())
    if packet["images"][item["path"]]["sha256"] != item["sha256"]:
        raise ValueError("规格实拍与本次分镜分析输入不符")
    appearance = approved_fact(facts, "F02", "visual_reference")["value"]
    images = [url]
    texture_note = ""
    texture = confirmed.get("surface_appearance")
    if texture:
        verified = approved_fact(facts, "F04", "detail_visual")
        for source in verified["evidence"]:
            field = source["path"]
            if field not in texture["sources"] or not field.startswith("detailImages["):
                continue
            if (packet["images"].get(field, {}).get("sha256") != source["sha256"]
                    or sha(Path(source["file"]).read_bytes()) != source["sha256"]):
                raise ValueError("绒面细节与本次核准素材不符")
            detail_url = image_url(source["url"])
            if not detail_url.startswith("https://"):
                raise ValueError("细节图需要 HTTPS 地址")
            images.append(detail_url)
            texture_note = ("Use image 2 only for the pile, scalloped cut edge and scale of the printed motifs. "
                            "Ignore its typography, panels and arrangement.")
            break
    prompt = "\n".join(part for part in (
        "Create one unlettered 3:4 product photograph for an Ozon listing.",
        "Image 1 is the identity reference. Isolate one cloth from the supplier display. "
        "Match its base colour, repeated print, spacing and silhouette. Preserve the abstract fruit shapes "
        "and short brown stems. Keep all four corners visible. Show only the cloth and its contact shadow.",
        texture_note,
        "Verified colour and print: " + appearance["baseColor"] + " / " + appearance["design"],
        "Reviewed composition: " + hero["compositionZh"],
        "Keep the top 27% quiet for the later Russian title. Give the cloth about 85–90% of the frame width "
        "in the lower area with clear side margins. Separate its pale green edge from a warm ivory matte "
        "surface using soft, directional window light. Keep the fibres legible at thumbnail size.",
        "Render the photographic layer only. Omit all lettering, icons, measurements, other products and packaging.",
    ) if part)
    return {"aspect_ratio": "3:4", "image": images, "prompt": prompt}


def build_request(analysis, facts_path=DEFAULT_FACTS):
    content = reviewed_content(analysis, facts_path)
    return image_parameters(read_env()) | content


@contextmanager
def request_lock(path):
    with path.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield  # Closing the file also releases the OS lock.


def generate_reference(analysis, output, facts_path=DEFAULT_FACTS):
    payload = build_request(analysis, facts_path)
    return submit_reference(payload, output)


def submit_reference(payload, output, *, basename="hero-base"):
    private = PRIVATE if output.resolve() == OUT.resolve() else PRIVATE / sha(str(output.resolve()).encode())
    private.mkdir(mode=0o700, parents=True, exist_ok=True)
    with request_lock(private / "run.lock"):
        record = output / "result.json"
        previous = json.loads(record.read_bytes()) if record.exists() else None
        if previous and previous["request"] != payload:
            if previous["state"] == "delivered":
                if sha((output / previous["file"]).read_bytes()) != previous["sha256"]:
                    raise ValueError("已归档的底图校验失败")
                print("此目录已完成旧版请求。试用新配置请在新的 --run-dir 中放入已审核的 analysis 目录。")
                return True
            if previous["state"] in {"prepared", "awaiting_original_result", "lookup_error", "unconfirmed"}:
                # An interrupted older request must still be recoverable after a prompt upgrade.
                return run(output, private, allow_create=False, payload=previous["request"],
                           expected_ratio=(3, 4), basename=basename)
            raise ValueError("此目录已有不同参数的请求记录。请在新的 --run-dir 中复用已审核的 analysis 目录。")
        return run(output, private, allow_create=True, payload=payload, expected_ratio=(3, 4), basename=basename)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", default=str(PILOT.parent), help="包含已审核 analysis 目录的运行目录")
    parser.add_argument("--facts", type=Path, default=DEFAULT_FACTS)
    parser.add_argument("--print-request", action="store_true", help="打印实际请求参数，供调用前检查")
    args = parser.parse_args()
    if not args.run_dir.strip():
        parser.error('--run-dir 为空。请先设置 run 变量，或省略 --run-dir 来使用已审核样例。')
    run_dir = Path(args.run_dir)
    analysis = run_dir / "analysis"
    if not (analysis / "storyboard.json").is_file():
        parser.error(f"找不到 {analysis / 'storyboard.json'}。请指定包含已审核 analysis 目录的运行目录。")
    if args.print_request:
        print(json.dumps(build_request(analysis, args.facts), ensure_ascii=False, indent=2))
        return True
    return generate_reference(analysis, run_dir / "reference-generation", args.facts)


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
