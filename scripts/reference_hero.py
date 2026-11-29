"""Submit one reference-guided pilot hero, then only recover the same operation."""
import json
from pathlib import Path

from .collect import image_url, sha
from .hero import DEFAULT_FACTS, PROMPT, reference
from .image_smoke import PAYLOAD, run
from .product_analysis import PILOT

OUT = PILOT.parent / "reference-generation"
PRIVATE = Path(".local/image-api") / "6194052738830-reference"


def main():
    import fcntl

    facts = json.loads(DEFAULT_FACTS.read_bytes())
    item, raw = reference(facts)
    board = json.loads((PILOT / "storyboard.json").read_bytes())
    if (board["stage"] != "reviewed" or board["skuId"] != facts["selectedSku"]["skuId"]
            or item["path"] not in board["cards"][0]["sourceFields"]):
        raise ValueError("参考图与已核准分镜不符")
    url = image_url(item["url"])
    if not url.startswith("https://") or sha(raw) != item["sha256"]:
        raise ValueError("参考图校验失败")
    payload = PAYLOAD | {"aspect_ratio": "3:4", "image": [url], "prompt": PROMPT +
                         " Copy the exact scalloped cut edge and the abstract print from the photograph. "
                         "Never redraw the print as realistic avocado halves or add leaves, loops or seams."}
    PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (PRIVATE / "run.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return run(OUT, PRIVATE, allow_create=True, payload=payload, expected_ratio=(3, 4), basename="hero-base")


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
