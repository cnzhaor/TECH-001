"""Persist an interactive collector → review → listing-card run."""
import io
import json
import re
import threading
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageOps

from . import collect, product_analysis as analysis
from .collect import atomic, save_json, sha
from .hero import DEFAULT_FACTS, font_path
from .image_smoke import PAYLOAD
from .listing_layout import PAPER, lettering
from .reference_hero import build_request, submit_reference
from .final_suite import render_run
from .suite import CANVAS, png_bytes, write_frames

ROOT = Path(".local/runs/workflows")
SAMPLE = Path("samples/1688")
FILES = ("01-hero.png", "02-detail.png", "03-dimensions.png", "04-dishes.png")
PHASE = {"collect": "select", "analyze": "assets", "plan": "facts", "confirm": "board",
         "generate": "planned", "recover": "pending", "render": "review", "discard": "review"}
guard = threading.Lock()
running = set()


def read(path):
    return json.loads(path.read_bytes())


def job(key):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key) or not (ROOT / key / "flow.json").exists():
        raise ValueError("找不到此工作记录，请重新导入。")
    return ROOT / key


def create(raw):
    products = collect.products_from(raw)
    choices = [{"offer": str(p["offerId"]), "name": str(p.get("productName") or p["offerId"]),
                "skus": [{"id": k, "name": str(v.get("name") or k)} for k, v, _ in collect.variants(p)]}
               for p in products]
    if not any(p["skus"] for p in choices):
        raise ValueError("导出文件中没有 SKU，请在商品详情页重新导出。")
    d = ROOT / uuid.uuid4().hex
    atomic(d / "export.json", raw)
    save_json(d / "flow.json", {"id": d.name, "phase": "select", "revision": 0, "products": choices})
    return snapshot(d)


def snapshot(d):
    s = read(d / "flow.json")
    if s.get("busy") and d.name not in running:
        s.update(busy=False, message="上次操作中断，可继续当前步骤。")
    return s


def assets(s):
    manifest = Path(s["manifest"])
    return {field: dict(row, file=str(manifest.parent / row["file"]))
            for row in read(manifest)["assets"] if row["status"] == "ready" for field in row["sourceFields"]}


def materialize(d, s, body):
    raw = (d / "export.json").read_bytes()
    _, p = collect.select([(str(p["offerId"]), p) for p in collect.products_from(raw)], body["offer"], "商品")
    sku, variant, idx = collect.select(collect.variants(p), body["sku"], "SKU")
    if not variant.get("_skuImage"):
        raise ValueError("该 SKU 缺少规格实拍，请在采集插件中补齐后导入。")
    cached = {a["url"]: a for a in read(SAMPLE / "manifest.json")["assets"]}
    def load(url, offer):
        collect.image_url(url)
        item = cached.get(url)
        if item and (SAMPLE / item["file"]).is_file():
            raw_image = (SAMPLE / item["file"]).read_bytes()
            if sha(raw_image) == item["sha256"]:
                return raw_image
        return collect.fetch(url, offer)
    manifest, report = collect.ingest(raw, p, sku, variant, idx, d / "collected", loader=load)
    sku_field = f"skuList[{idx}]._skuImage"
    fields = assets({"manifest": str(manifest)})
    if sku_field not in fields:
        raise ValueError("SKU 实拍下载失败，请检查网络后重试。")
    return dict(phase="assets", manifest=str(manifest), sku=sku, skuField=sku_field, offer=body["offer"],
                skuName=variant.get("name", sku), details=[i for i in range(len(p.get("detailImages") or []))
                                                          if f"detailImages[{i}]" in fields],
                downloaded=report["ready"], total=report["total"])


def extract(d, s, body):
    selected = body.get("details")
    if (not isinstance(selected, list) or not 1 <= len(selected) <= 8
            or any(type(i) is not int or i not in s["details"] for i in selected)):
        raise ValueError("请选择 1 至 8 张同款详情图。")
    out = d / "analysis"
    # A changed selection is a fresh model input. Keep the previous attempt for inspection.
    attempt = d / "selection.json"
    if attempt.exists() and read(attempt) != selected and out.exists():
        out.rename(d / ("analysis-" + uuid.uuid4().hex))
    save_json(attempt, selected)
    analysis.candidates(SimpleNamespace(raw=d / "export.json", manifest=Path(s["manifest"]),
                                        sku=s["sku"], details=selected, out=out))
    return dict(phase="facts", facts=read(out / "candidates.json")["facts"],
                fields=read(out / "input.json")["fields"])


def plan(d, s, body):
    out = d / "analysis"
    keys = body["keys"]
    facts = read(out / "candidates.json")["facts"]
    if not isinstance(keys, list) or any(k not in facts or facts[k]["status"] != "candidate"
                                          or k not in set.union(*analysis.ROLES.values()) for k in keys):
        raise ValueError("仅可采用有证据且适用于成图的候选项。")
    if not all(set(keys) & allowed for allowed in analysis.ROLES.values()):
        raise ValueError("四张卡分别需要品名或外观、细节、本体尺寸和用途的直接证据。请返回选材补充实拍。")
    review = {"candidateSha256": sha((out / "candidates.json").read_bytes()), "approvedKeys": sorted(set(keys))}
    rev = out / "review.json"
    if rev.exists() and read(rev) != review and (out / "planner-run.json").exists():
        (out / "planner-run.json").rename(d / ("planner-" + uuid.uuid4().hex + ".json"))
    save_json(rev, review)
    analysis.storyboard(SimpleNamespace(out=out, review=rev, general_product=True))
    cards = read(out / "storyboard.json")["cards"]
    photos = set(read(out / "input.json")["images"])
    options = {r["role"]: sorted(photos.intersection(src for k in r["factKeys"] for src in facts[k]["sources"]))
               for r in cards}
    return dict(phase="board", cards=cards, options=options)


def confirm(d, s, body):
    out = d / "analysis"
    changes, pictures = {}, {}
    for r in s["cards"]:
        role = r["role"]
        edit = body["cards"][role]
        copy = edit["copy"].strip()
        comp = edit["composition"].strip()
        if not 1 <= len(copy.splitlines()) <= 3 or any(not line.strip() or len(line) > 65 for line in copy.splitlines()):
            raise ValueError("每张卡可填写 1 至 3 行俄语，每行最多 65 个字符。")
        if not comp or len(comp) > 1400:
            raise ValueError("请填写每张卡的构图说明（最多 1400 字）。")
        fields = list(r["sourceFields"])
        if role in ("detail", "scene"):
            field = edit["photo"]
            if field not in s["options"][role]:
                raise ValueError("细节图和场景图需选择其已核准事实中的实拍。")
            pictures[role] = field
            fields = [x for x in fields if x not in s["options"][role]] + [field]
        changes[role] = dict(copyRu=copy, compositionZh=comp, sourceFields=fields)
    _, facts = analysis.approved(out, out / "review.json")
    analysis.validate_plan([row | changes[row["role"]] for row in s["cards"]], facts)
    review = {"plannerRunSha256": sha((out / "planner-run.json").read_bytes()), "changes": changes}
    save_json(out / "storyboard-review.json", review)
    analysis.storyboard(SimpleNamespace(out=out, review=out / "review.json", general_product=True))
    return dict(phase="planned", photos=pictures, cards=read(out / "storyboard.json")["cards"])


def request(d, s):
    out = d / "analysis"
    board = read(out / "storyboard.json")
    selected, facts = analysis.approved(out, out / "review.json")
    if (board["stage"] != "reviewed" or board["skuId"] != s["sku"] or selected["offerId"] != s["offer"]
            or board["reviewSha256"] != sha((out / "review.json").read_bytes())):
        raise ValueError("分镜复核记录已变更，请重新确认。")
    analysis.validate_plan(board["cards"], facts)
    fields = list(dict.fromkeys([s["skuField"], s["photos"]["detail"]]))
    refs = assets(s)
    packet = read(out / "input.json")
    for f in fields:
        if sha(Path(refs[f]["file"]).read_bytes()) != packet["images"][f]["sha256"]:
            raise ValueError("所选实拍文件已变化，请重新导入。")
    archived = read(DEFAULT_FACTS)
    if (packet["rawSha256"] == archived["rawSha256"] and s["sku"] == archived["selectedSku"]["skuId"]
            and s["photos"]["detail"] == "detailImages[18]" and s["skuField"] in board["cards"][0]["sourceFields"]
            and "detailImages[18]" in facts.get("surface_appearance", {}).get("sources", [])):
        for group in [archived["referenceAssets"], *(row["evidence"] for row in archived["facts"])]:
            for item in group:
                if "file" in item:
                    item["file"] = str(SAMPLE / "images" / Path(item["file"]).name)
        save_json(d / "facts.json", archived)
        return build_request(out, d / "facts.json")
    return PAYLOAD | {"aspect_ratio": "3:4", "image": [collect.image_url(refs[f]["url"]) for f in fields],
                      "prompt": "Create an unlettered 3:4 Ozon product photo. Image 1 defines the selected SKU. "
                      "Use any detail reference only for texture and pattern scale. Match colour, shape, print and "
                      "proportions. No extra items or lettering. Leave the upper quarter clear for the title. "
                      + board["cards"][0]["compositionZh"]}


def generate(d, s, body):
    generation = d / s.get("generationDir", "reference-generation")
    if not submit_reference(request(d, s), generation):
        status = read(generation / "result.json")["state"]
        if status in {"awaiting_original_result", "lookup_error", "unconfirmed", "prepared"}:
            return dict(phase="pending", message="接口尚未交付，可以查询原请求。")
        return dict(phase="planned", generationDir="generation-" + uuid.uuid4().hex,
                    message="本次请求已结束（" + status + "）。请核查额度或接口后重试。")
    result = read(generation / "result.json")
    return dict(phase="review", digest=result["sha256"])


def base(d, s):
    folder = d / s.get("generationDir", "reference-generation")
    result = read(folder / "result.json")
    file = folder / result["file"]
    if result["state"] != "delivered" or sha(file.read_bytes()) != s["digest"] or result["sha256"] != s["digest"]:
        raise ValueError("底图与待审版本不符。")
    return file


def render(d, s, body):
    if body.get("digest") != s["digest"]:
        raise ValueError("请核对当前版本底图后生成套图。")
    reviewed_base = base(d, s)
    board = read(d / "analysis/storyboard.json")
    ref = assets(s)
    generation = reviewed_base.parent
    if read(generation / "result.json")["request"] != request(d, s):
        raise ValueError("当前素材与生成时的请求不符。")
    board_sha = sha((d / "analysis/storyboard.json").read_bytes())
    save_json(generation / "review.json", dict(acceptedBaseSha256=s["digest"],
              referenceSha256=ref[s["skuField"]]["sha256"], storyboardSha256=board_sha,
              method="操作者并列核对 SKU 实拍与生成底图后采用"))
    dest = d / "suite-final"
    copies = [card["copyRu"].splitlines() for card in board["cards"]]
    if ((d / "facts.json").is_file() and generation.name == "reference-generation"
            and s["photos"] == {"detail": "detailImages[18]", "scene": "detailImages[11]"}
            and list(map(len, copies)) == [2, 2, 2, 1] and copies[2][1] == "25 × 25 см"
            and len(read(generation / "result.json")["request"]["image"]) == 2):
        render_run(d, dest, facts_path=d / "facts.json")
    else:
        render_photo_cards(s, ref, reviewed_base, board, board_sha, dest)
    buff = io.BytesIO()
    with zipfile.ZipFile(buff, "w") as archive:
        for name in (*FILES, "overview.png", "suite-manifest.json"):
            archive.write(dest / name, name)
    atomic(dest / "suite.zip", buff.getvalue())
    return dict(phase="done")


def render_photo_cards(s, ref, reviewed_base, board, board_sha, dest):
    font = font_path("Arial Bold.ttf", None)
    frames = []
    for file, row in zip(FILES, board["cards"]):
        role = row["role"]
        photo = reviewed_base if role in ("hero", "dimensions") else Path(ref[s["photos"][role]]["file"])
        if role in ("detail", "scene") and sha(photo.read_bytes()) != ref[s["photos"][role]]["sha256"]:
            raise ValueError("所选实拍校验失败。")
        canvas = Image.new("RGB", CANVAS, PAPER)
        draw = ImageDraw.Draw(canvas)
        with Image.open(photo) as src:
            img = ImageOps.contain(src.convert("RGB"), (1080, 1440 if role == "hero" else 1080))
        canvas.paste(img, ((1080 - img.width)//2, (1440 - img.height)//2 if role == "hero" else 340+(1080-img.height)//2))
        placements = []
        for i, line in enumerate(row["copyRu"].splitlines()):
            lettering(draw, placements, font, line, 74, (54, 40+i*94), row["factKeys"])
        frames.append((file, canvas, dict(role=role, sourceFields=row["sourceFields"], factKeys=row["factKeys"],
                      visualSource=s["photos"].get(role, "approved_generation"), imageSha256=sha(photo.read_bytes()),
                      copy=placements)))
    write_frames(dest, {"offerId": s["offer"], "selectedSku": {"skuId": s["sku"]}}, font,
                 frames, png_bytes(frames[0][1]), stage="final", storyboardSha256=board_sha)


OPS = {"collect": materialize, "analyze": extract, "plan": plan, "confirm": confirm,
       "generate": generate, "recover": generate, "render": render,
       "discard": lambda d, s, b: dict(phase="board", generationDir="generation-"+uuid.uuid4().hex)}


def step(d, action, body):
    with guard:
        s = snapshot(d)
        if d.name in running or s["revision"] != body.get("revision"):
            raise ValueError("任务已更新，请刷新当前步骤。")
        if action == "back" and s["phase"] in ("facts", "board", "planned"):
            target = {"facts": "assets", "board": "facts", "planned": "board"}[s["phase"]]
            # A revised plan gets its own immutable model request directory.
            s.update(phase=target, revision=s["revision"]+1, busy=False, message="",
                     generationDir="generation-"+uuid.uuid4().hex)
            if target == "facts":
                (d / "analysis/storyboard-review.json").unlink(missing_ok=True)
            save_json(d / "flow.json", s)
            return s
        if PHASE.get(action) != s["phase"]:
            raise ValueError("请按当前步骤操作。")
        s.update(busy=True, revision=s["revision"]+1, message="")
        running.add(d.name)
        save_json(d / "flow.json", s)
        threading.Thread(target=work, args=(d, dict(s), action, body), daemon=True).start()
        return s


def work(d, s, action, body):
    try:
        s.update(OPS[action](d, s, body))
    except Exception as exc:
        s["message"] = str(exc)[:400] if isinstance(exc, ValueError) else "当前步骤失败，请检查素材、模型配置与网络后重试。"
    finally:
        with guard:
            s.update(busy=False, revision=s["revision"]+1)
            save_json(d / "flow.json", s)
            running.discard(d.name)
