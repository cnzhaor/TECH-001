"""Persist an interactive collector → review → listing-card run."""
import io
import json
import re
import threading
import uuid
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from PIL import Image

from . import card_generation, collect, ozon_library, studio_trace, product_analysis as analysis
from .collect import atomic, save_json, sha
from .hero import font_path
from . import listing_layout as layout
from .reference_hero import submit_reference
from .suite import write_frames

ROOT = Path(".local/runs/workflows")
SAMPLE = Path("samples/1688")
RACK_SAMPLE = SAMPLE / "940904738256"
RACK_SAMPLE_SKU = "5840649585397"
FILES = ("01-hero.png", "02-detail.png", "03-dimensions.png", "04-dishes.png")
SUITE_FILES = (*FILES, "overview.png", "suite-manifest.json", "suite.zip")
SIX_FILES = ("01-hero.png", "02-detail.png", "03-selling-point.png", "04-function.png",
             "05-dimensions.png", "06-scene.png")
PHOTO_ROLES = {"detail", "selling_point", "function", "scene"}
ARTIFACT_FILES = {*SUITE_FILES, *SIX_FILES, "01-product.png"}
RENDER_SOURCES = tuple(Path(__file__).resolve().with_name(name) for name in
                       ("studio_flow.py", "card_generation.py", "listing_layout.py", "product_analysis.py", "suite.py"))
RENDER_BUILD = sha("\n".join(sha(path.read_bytes()) for path in RENDER_SOURCES).encode("ascii"))
PHASE = {"auto_generate": "assets", "collect": "select", "collect_recommend": "select", "recommend": "assets",
         "analyze": "assets", "references": "facts", "confirm": "board",
         "confirm_generate": "board", "generate": "planned", "recover": "pending", "retry_cards": "failed"}
guard = threading.Lock()
suite_guard = threading.Lock()
running = set()


def read(path):
    return json.loads(path.read_bytes())


def job(key):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key) or not (ROOT / key / "flow.json").exists():
        raise ValueError("找不到此工作记录，请重新导入。")
    return ROOT / key


def create(raw, preferred_sku=None):
    products = collect.products_from(raw)
    choices = [{"offer": str(p["offerId"]), "name": str(p.get("productName") or p["offerId"]),
                "skus": [{"id": k, "name": str(v.get("name") or k)} for k, v, _ in collect.variants(p)]}
               for p in products]
    if not any(p["skus"] for p in choices):
        raise ValueError("导出文件中没有 SKU，请在商品详情页重新导出。")
    d = ROOT / uuid.uuid4().hex
    atomic(d / "export.json", raw)
    state = {"id": d.name, "phase": "select", "revision": 0, "products": choices}
    studio_trace.log_action(state, "import", "completed")
    if preferred_sku:
        state["preferredSku"] = preferred_sku
    save_json(d / "flow.json", state)
    return snapshot(d)


def create_sample(sample):
    if sample == "dishcloth":
        return create((SAMPLE / "export.json").read_bytes())
    if sample == "rack":
        return create((RACK_SAMPLE / "export.json").read_bytes(), preferred_sku=RACK_SAMPLE_SKU)
    raise ValueError("找不到此示例商品。")


def snapshot(d):
    s = read(d / "flow.json")
    if s.get("busy") and d.name not in running:
        s.update(busy=False, message="上次操作中断，可继续当前步骤。")
    if s["phase"] in ("pending", "review") and not s.get("cardBatch") and not s.get("busy"):
        s.update(phase="planned", message="此任务已有分镜，可按分镜逐张生成整套图片。")
    if s["phase"] == "references" and s.get("ozonReference"):
        for key in ("rules", "selections"):
            entries = s["ozonReference"].get(key, {})
            if "hero" in entries:
                entries["product"] = entries.pop("hero")
    if s["phase"] == "facts" and not s.get("busy"):
        candidates = read(d / "analysis/candidates.json")
        facts = candidates["facts"]
        eligible = set.union(*analysis.SIX_ROLES.values())
        s.update(facts=facts, verifiedKeys=[k for k, row in facts.items() if k in eligible and row["status"] == "candidate"])
    if s["phase"] == "board" and not s.get("busy"):
        refs = assets(s)
        s["options"]["dimensions"] = sorted(read(d / "analysis/input.json")["images"])
        s["photoRegions"] = {field: layout.PHOTO_REGIONS[refs[field]["sha256"]]
                             for role in PHOTO_ROLES & s["options"].keys() for field in s["options"][role]
                             if refs[field]["sha256"] in layout.PHOTO_REGIONS}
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
    sample = RACK_SAMPLE if str(p["offerId"]) == RACK_SAMPLE.name else SAMPLE
    cached = {a["url"]: a for a in read(sample / "manifest.json")["assets"]}
    def load(url, offer):
        collect.image_url(url)
        item = cached.get(url)
        if item and (sample / item["file"]).is_file():
            raw_image = (sample / item["file"]).read_bytes()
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


def recommend(d, s, body):
    out = d / "photo-selection" / uuid.uuid4().hex
    choices = analysis.recommend_details((d / "export.json").read_bytes(), Path(s["manifest"]),
                                         s["sku"], s["details"], out)
    return dict(phase="assets", selectedDetails=list(choices), photoReasons=choices)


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
    return dict(phase="facts", selectedDetails=selected, facts=read(out / "candidates.json")["facts"],
                fields=read(out / "input.json")["fields"])


def reference_step(d, s, body):
    keys = body.get("keys")
    if not isinstance(keys, list) or not keys or any(key not in s["facts"]
            or s["facts"][key]["status"] != "candidate" for key in keys):
        raise ValueError("请先勾选有证据的事实。")
    design = ozon_library.select(d / "analysis", {key: s["facts"][key] for key in keys})
    return dict(phase="references", factKeys=keys, ozonReference=design)


def plan(d, s, body):
    out = d / "analysis"
    keys = body["keys"]
    six_cards = body.get("cardCount") == 6
    facts = read(out / "candidates.json")["facts"]
    if not isinstance(keys, list) or any(k not in facts or facts[k]["status"] != "candidate"
                                          or k not in set.union(*analysis.ROLES.values()) for k in keys):
        raise ValueError("仅可采用有证据且适用于成图的候选项。")
    roles = analysis.SIX_ROLES if six_cards else analysis.ROLES
    if not all(set(keys) & allowed for allowed in roles.values()):
        raise ValueError("套图需要品名或外观、细节、本体尺寸和用途的直接证据。请返回选材补充实拍。")
    review = {"candidateSha256": sha((out / "candidates.json").read_bytes()), "approvedKeys": sorted(set(keys))}
    if six_cards:
        review["cardCount"] = 6
        reference = dict(s.get("ozonReference") or {})
        if not reference.get("library") or set(keys) != set(s.get("factKeys", [])):
            raise ValueError("请返回核对事实，从题包参考库重新选择。")
        rules = body.get("designRules", {})
        if (not isinstance(rules, dict) or set(rules) != set(roles)
                or any(not isinstance(value, str) or len(value) > 1000 for value in rules.values())):
            raise ValueError("请检查六类图片的生图规则，每条最多 1000 字。")
        modes = body.get("photoLayouts", {})
        if (not isinstance(modes, dict) or set(modes) != PHOTO_ROLES
                or any(mode not in ("light", "dark") for mode in modes.values())):
            raise ValueError("请为实拍卡选择浅色或深色画布。")
        reference.update(rules={key: value.strip() for key, value in rules.items()}, photoLayouts=modes)
        review["ozonReference"] = reference
    rev = out / "review.json"
    if (out / "planner-run.json").exists():
        (out / "planner-run.json").rename(d / ("planner-" + uuid.uuid4().hex + ".json"))
        (out / "storyboard-review.json").unlink(missing_ok=True)
    save_json(rev, review)
    analysis.storyboard(SimpleNamespace(out=out, review=rev, general_product=True, six_cards=six_cards))
    cards = read(out / "storyboard.json")["cards"]
    photos = set(read(out / "input.json")["images"])
    options = {r["role"]: sorted(photos.intersection(src for k in r["factKeys"] for src in facts[k]["sources"]))
               for r in cards}
    options["dimensions"] = sorted(photos)
    photos, crops = {}, {}
    if six_cards:
        for row in cards:
            role = row["role"]
            if role == "dimensions":
                if "photoField" not in row:
                    raise ValueError("尺寸分镜缺少选材结果，请重新生成分镜。")
                field, crop = row["photoField"], row.get("crop")
                if field is None and crop is None:
                    continue
                if field not in options[role] or (crop is not None and not valid_crop(crop)):
                    raise ValueError("尺寸分镜所选实拍或裁切范围无效，请重新生成分镜。")
                photos[role] = field
                if crop is not None:
                    crops[role] = {"field": field, "bounds": crop}
                continue
            if role not in PHOTO_ROLES:
                continue
            field, crop = row.get("photoField"), row.get("crop")
            if field not in options[role] or field not in row["sourceFields"] or not valid_crop(crop):
                raise ValueError("分镜未给出有效的实拍或裁切范围，请重新生成分镜。")
            photos[role] = field
            crops[role] = {"field": field, "bounds": crop}
    return dict(phase="board", cards=cards, options=options, photos=photos, photoCrops=crops,
                ozonReference=review.get("ozonReference"))


def valid_crop(crop):
    return (isinstance(crop, list) and len(crop) == 4
            and all(type(edge) is int and 0 <= edge <= 100 for edge in crop)
            and crop[2] - crop[0] >= 5 and crop[3] - crop[1] >= 5)


def confirm(d, s, body):
    out = d / "analysis"
    changes, pictures, crops = {}, {}, {}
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
        field = edit.get("photo")
        if role in PHOTO_ROLES or (role == "dimensions" and field):
            if field not in s["options"][role]:
                raise ValueError("该卡片需选择其已核准事实中的实拍。")
            pictures[role] = field
            if edit.get("crop") is not None:
                crop = edit["crop"]
                if not valid_crop(crop):
                    raise ValueError("请保留宽、高各至少 5% 的实拍裁切区域。")
                if crop != [0, 0, 100, 100]:
                    crops[role] = {"field": field, "bounds": crop}
            if role in PHOTO_ROLES:
                fields = [x for x in fields if x not in s["options"][role]] + [field]
        changes[role] = dict(copyRu=copy, compositionZh=comp, sourceFields=fields)
        if role == "dimensions":
            changes[role].update(photoField=field or None, crop=crops.get(role, {}).get("bounds"))
    _, facts = analysis.approved(out, out / "review.json")
    analysis.validate_plan([row | changes[row["role"]] for row in s["cards"]], facts)
    review = {"plannerRunSha256": sha((out / "planner-run.json").read_bytes()), "changes": changes}
    save_json(out / "storyboard-review.json", review)
    analysis.storyboard(SimpleNamespace(out=out, review=out / "review.json", general_product=True,
                                        six_cards=len(s["cards"]) == len(SIX_FILES)))
    return dict(phase="planned", photos=pictures, photoCrops=crops, cards=read(out / "storyboard.json")["cards"])


def generate(d, s, body):
    board_file = d / "analysis/storyboard.json"
    board_sha = sha(board_file.read_bytes())
    if not s.get("cardBatch"):
        cards = card_generation.prepare(d / "analysis", s, read(board_file), assets(s))
        batch = d / "card-generations" / uuid.uuid4().hex
        save_json(batch / "requests.json", {"storyboardSha256": board_sha, "cards": cards})
        s.update(cardBatch=batch.name, cardAttempts={}, cardDigests={})
    batch = d / "card-generations" / s["cardBatch"]
    plan = read(batch / "requests.json")
    if plan["storyboardSha256"] != board_sha:
        raise ValueError("分镜已更新，请返回分镜开始新一轮生成。")
    cards = plan["cards"]
    # Preserve requests already submitted under the old protocol. Only new submissions need new prompts.
    unsent = [role for role, card in cards.items() if card.get("layout") != "model"
              and role not in s["cardDigests"]
              and not (batch / f"{role}-{s['cardAttempts'].get(role, 0)}" / "result.json").exists()]
    if unsent:
        cards.update(card_generation.prepare(d / "analysis", s, read(board_file), assets(s), roles=unsent))
        save_json(batch / "requests.json", plan)
    s.update(phase="pending", autoRecover=False)
    save_json(d / "flow.json", s)
    for role, card in cards.items():
        if role in s["cardDigests"]:
            continue
        folder = batch / f"{role}-{s['cardAttempts'].get(role, 0)}"
        s["currentCard"] = card_generation.NAMES[role]
        save_json(d / "flow.json", s)
        previous = read(folder / "result.json") if (folder / "result.json").exists() else {}
        if previous.get("state") != "delivered":
            if not submit_reference(card["payload"], folder, basename="visual"):
                status = read(folder / "result.json")["state"]
                if status in {"awaiting_original_result", "lookup_error", "unconfirmed", "prepared"}:
                    return dict(phase="pending", autoRecover=status == "awaiting_original_result",
                                message=f"{s['currentCard']}等待接口交付。")
                return dict(phase="failed", failedCard=role, message=f"{s['currentCard']}生成失败（{status}）。")
        report = read(folder / "result.json")
        if (report["state"] != "delivered" or report["request"] != card["payload"]
                or sha((folder / report["file"]).read_bytes()) != report["sha256"]):
            raise ValueError("生成结果与本图位的请求不一致。")
        s["cardDigests"][role] = report["sha256"]
        save_json(d / "flow.json", s)
    s["currentCard"] = "打包套图"
    save_json(d / "flow.json", s)
    ensure_suite(d, s)
    return dict(phase="done", message="")


def retry_cards(d, s, body):
    role = s["failedCard"]
    s["cardAttempts"][role] = s["cardAttempts"].get(role, 0) + 1
    return generate(d, s, body)


def base(d, s):
    folder = d / s.get("generationDir", "reference-generation")
    result = read(folder / "result.json")
    file = folder / result["file"]
    if result["state"] != "delivered" or sha(file.read_bytes()) != s["digest"] or result["sha256"] != s["digest"]:
        raise ValueError("底图与待审版本不符。")
    return file


def ensure_suite(d, s):
    board_raw = (d / "analysis/storyboard.json").read_bytes()
    board_sha = sha(board_raw)
    selection = {"base": s.get("cardDigests", s.get("digest")), "batch": s.get("cardBatch"), "board": board_sha, "build": RENDER_BUILD,
                 "photos": s["photos"], "crops": s.get("photoCrops", {})}
    version = sha(json.dumps(selection, sort_keys=True).encode("ascii"))
    destination = d / "suites" / version
    board = json.loads(board_raw)
    six_cards = len(board["cards"]) == len(SIX_FILES)
    files = SIX_FILES if six_cards else FILES
    if s.get("cardBatch"):
        files = ("01-product.png", *files[1:])
    artifacts = (*files, "overview.png", "suite-manifest.json", "suite.zip")
    if all((destination / name).is_file() for name in artifacts):
        return destination

    with suite_guard:
        if all((destination / name).is_file() for name in artifacts):
            return destination
        destination.parent.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix="render-", dir=destination.parent) as tmp:
            staging = Path(tmp) / version
            if s.get("cardBatch"):
                batch = d / "card-generations" / s["cardBatch"]
                plan = read(batch / "requests.json")
                if plan["storyboardSha256"] != board_sha:
                    raise ValueError("生成记录与本次分镜不符。")
                frames, font = card_generation.frames(batch, s, board, plan["cards"], files)
            else:
                # Completed workspaces from the single-image pipeline retain their reviewed inputs.
                reviewed_base = base(d, s)
                refs = assets(s)
                approval = read(reviewed_base.parent / "review.json")
                if (approval["acceptedBaseSha256"] != s["digest"]
                        or approval["referenceSha256"] != refs[s["skuField"]]["sha256"]
                        or approval["storyboardSha256"] != board_sha or board["stage"] != "reviewed"
                        or board["skuId"] != s["sku"] or board["offerId"] != s["offer"]):
                    raise ValueError("已审核的底图与分镜不一致。")
                packet = read(d / "analysis/input.json")
                frames, font = render_photo_cards(s, refs, packet["images"], reviewed_base, board, files)
            metadata = {"stage": "final", "storyboardSha256": board_sha, "renderBuild": RENDER_BUILD}
            if "ozonReference" in board:
                metadata["ozonReference"] = board["ozonReference"]
            write_frames(staging, {"offerId": s["offer"], "selectedSku": {"skuId": s["sku"]}}, font,
                         frames, **metadata)
            with zipfile.ZipFile(staging / "suite.zip", "w") as archive:
                for name in artifacts[:-1]:
                    archive.write(staging / name, name)
            if destination.exists():
                destination.rename(destination.with_name("incomplete-" + uuid.uuid4().hex))
            staging.rename(destination)
    return destination


def render_photo_cards(s, ref, packet_images, reviewed_base, board, files):
    font = font_path("Arial Bold.ttf", None)
    frames = []
    with Image.open(reviewed_base) as image:
        backdrop = image.convert("RGB")
    for file, row in zip(files, board["cards"], strict=True):
        role = row["role"]
        copy = row["copyRu"].splitlines()
        sources = []
        marks = {}
        field = s["photos"].get(role)
        digest = s["digest"]
        visual_source = field or "approved_generation"
        if role in PHOTO_ROLES and not field:
            raise ValueError("请先为实拍卡选择素材。")
        if field:
            raw = Path(ref[field]["file"]).read_bytes()
            digest = sha(raw)
            if digest != ref[field]["sha256"] or digest != packet_images[field]["sha256"]:
                raise ValueError("所选实拍校验失败。")
            with Image.open(io.BytesIO(raw)) as image:
                source = image.convert("RGB")
            custom = s.get("photoCrops", {}).get(role, {})
            crop = custom["bounds"] if custom.get("field") == field else None
        if role == "hero":
            canvas, placements = layout.browser_hero(backdrop, font, copy, row["factKeys"])
        elif role == "dimensions":
            region = layout.photo_regions(digest, source.size, crop, use_archived_regions=False)[0] if field else None
            primary = analysis.dimension_copy_lines(copy)[0]
            labels, lengths = analysis.dimension_axes(primary)
            canvas, placements, guides, frame = layout.browser_dimensions(
                source.crop(region) if field else None, font, copy, row["factKeys"], primary, labels, lengths)
            marks["guides"] = guides
            if field:
                sources.append({"path": field, "sha256": digest, "crop": region, "frame": frame})
            else:
                digest = None
                visual_source = "dimension_diagram"
        else:
            library = (board.get("ozonReference") or {}).get("library")
            regions = layout.photo_regions(digest, source.size, crop, use_archived_regions=not library)
            background = (board.get("ozonReference") or {}).get("photoLayouts", {}).get(role)
            canvas, placements, boxes = layout.browser_photo(role, source, regions, font, copy, row["factKeys"],
                                                              background)
            sources = [{"path": field, "sha256": digest, "crop": crop, "frame": box}
                       for crop, box in zip(regions, boxes)]
        selected = (board.get("ozonReference") or {}).get("selections", {}).get(role)
        if selected:
            marks["designReference"] = selected
            marks["designRule"] = board["ozonReference"]["rules"][role]
        frames.append((file, canvas, dict(role=role, sourceFields=row["sourceFields"], factKeys=row["factKeys"],
                      visualSource=visual_source, imageSha256=digest,
                      sources=sources, copy=placements, **marks)))
    return frames, font


OPS = {"collect": materialize, "recommend": recommend, "analyze": extract, "references": reference_step, "plan": plan, "confirm": confirm,
       "generate": generate, "recover": generate, "retry_cards": retry_cards}


def step(d, action, body):
    with guard:
        s = snapshot(d)
        if d.name in running or s["revision"] != body.get("revision"):
            raise ValueError("任务已更新，请刷新当前步骤。")
        if action == "revise" and s["phase"] == "done":
            suite = ensure_suite(d, s)
            atomic(suite / "storyboard.json", (d / "analysis/storyboard.json").read_bytes())
            for key in ("cardBatch", "cardDigests", "cardAttempts", "currentCard", "failedCard"):
                s.pop(key, None)
            s.update(phase="board", revising=True, revision=s["revision"] + 1, busy=False, message="")
            studio_trace.log_action(s, action, "completed")
            save_json(d / "flow.json", s)
            return snapshot(d)
        if action == "back" and s["phase"] in ("facts", "references", "board", "planned", "failed", "pending"):
            target = {"facts": "assets", "references": "facts", "board": "facts", "planned": "board", "failed": "board", "pending": "board"}[s["phase"]]
            if s["phase"] == "board" and s.get("ozonReference"):
                target = "references"
            for key in ("cardBatch", "cardDigests", "cardAttempts", "currentCard", "failedCard"):
                s.pop(key, None)
            # A revised plan gets its own immutable model request directory.
            s.update(phase=target, revision=s["revision"]+1, busy=False, message="",
                     generationDir="generation-"+uuid.uuid4().hex)
            if target in ("facts", "references"):
                (d / "analysis/storyboard-review.json").unlink(missing_ok=True)
            studio_trace.log_action(s, action, "completed")
            save_json(d / "flow.json", s)
            return snapshot(d)
        if action == "plan":
            expected = "references" if body.get("cardCount") == 6 else "facts"
        else:
            expected = PHASE.get(action)
        if expected != s["phase"]:
            raise ValueError("请按当前步骤操作。")
        s.update(busy=True, activeAction=action, revision=s["revision"]+1, message="")
        studio_trace.log_action(s, action, "started")
        running.add(d.name)
        save_json(d / "flow.json", s)
        threading.Thread(target=work, args=(d, dict(s), action, body), daemon=True).start()
        return s


def automatic_draft(d, s, body):
    def advance(result):
        s.update(result)
        save_json(d / "flow.json", s)

    advance(extract(d, s, body))
    keys = [key for key in set.union(*analysis.SIX_ROLES.values()) if s["facts"][key]["status"] == "candidate"]
    advance(reference_step(d, s, {"keys": sorted(keys)}))
    design = s["ozonReference"]
    advance(plan(d, s, {"cardCount": 6, "keys": s["factKeys"], "designRules": design["rules"],
                        "photoLayouts": design["photoLayouts"]}))
    edits = {row["role"]: {"copy": row["copyRu"], "composition": row["compositionZh"],
                           "photo": s["photos"].get(row["role"]),
                           "crop": s["photoCrops"].get(row["role"], {}).get("bounds")} for row in s["cards"]}
    advance(confirm(d, s, {"cards": edits}))
    return generate(d, s, {})


def work(d, s, action, body):
    requested = action
    outcome = "completed"
    try:
        if action == "collect_recommend":
            s.update(materialize(d, s, body), activeAction="recommend")
            save_json(d / "flow.json", s)
            action = "recommend"
        elif action == "recommend" and "details" in body:
            previous = body["details"]
            if not isinstance(previous, list) or any(type(i) is not int or i not in s["details"] for i in previous):
                raise ValueError("所选图片不在当前 SKU 素材中。")
            s["selectedDetails"] = list(dict.fromkeys(previous))
        if action == "auto_generate":
            s.update(automatic_draft(d, s, body))
            return
        if action == "confirm_generate":
            s.update(confirm(d, s, body))
            # Persist the approved edits before submitting the paid image request.
            save_json(d / "flow.json", s)
            action = "generate"
        s.update(OPS[action](d, s, body))
    except Exception as exc:
        outcome = "failed"
        s["message"] = str(exc)[:400] if isinstance(exc, ValueError) else "当前步骤失败，请检查素材、模型配置与网络后重试。"
    finally:
        with guard:
            if outcome == "completed" and s["phase"] in ("pending", "failed"):
                outcome = s["phase"]
            studio_trace.log_action(s, requested, outcome)
            s.pop("activeAction", None)
            s.update(busy=False, revision=s["revision"]+1)
            save_json(d / "flow.json", s)
            running.discard(d.name)
