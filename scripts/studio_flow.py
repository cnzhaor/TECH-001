"""Persist an interactive collector → review → listing-card run."""
import json
import re
import shutil
import threading
import uuid
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from PIL import Image

from . import card_composition as composition, card_generation, collect, ozon_library, studio_trace, product_analysis as analysis
from .collect import atomic, save_json, sha
from .image_generation import submit_reference
from .nerv import NervError, safe_id
from .suite import write_frames

ROOT = Path(".local/runs/workflows")
PROJECT = Path(__file__).resolve().parents[1]
SAMPLE_CATALOG = PROJECT / "workbench/sample-products.json"
SAMPLE_ROOT = PROJECT / "samples/1688"
FILES = ("01-hero.png", "02-detail.png", "03-dimensions.png", "04-dishes.png")
SIX_FILES = ("01-product.png", "02-detail.png", "03-selling-point.png", "04-function.png",
             "05-dimensions.png", "06-scene.png")
PHOTO_ROLES = {"detail", "selling_point", "function", "scene"}
ARTIFACT_FILES = {*FILES, *SIX_FILES, "overview.png", "suite-manifest.json", "suite.zip"}
RENDER_SOURCES = tuple(Path(__file__).resolve().with_name(name) for name in
                       ("studio_flow.py", "card_composition.py", "card_generation.py", "image_generation.py", "product_analysis.py", "suite.py", "studio_trace.py"))
RENDER_BUILD = sha("\n".join(sha(path.read_bytes()) for path in RENDER_SOURCES).encode("ascii"))
PHASE = {"auto_generate": "assets", "collect": "select", "collect_recommend": "select", "recommend": "assets",
         "analyze": "assets", "references": "facts", "plan": "references", "confirm": "board",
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


def sample_products():
    return [row for row in read(SAMPLE_CATALOG)
            if (SAMPLE_ROOT / row["folder"]).resolve().is_relative_to(SAMPLE_ROOT.resolve())
            and (SAMPLE_ROOT / row["folder"] / "export.json").is_file()]


def create_sample(sample_id):
    row = next((row for row in sample_products() if row["id"] == sample_id), None)
    if row is None:
        raise ValueError("找不到此示例商品。")
    return create((SAMPLE_ROOT / row["folder"] / "export.json").read_bytes(), sample=row)


def create(raw, *, sample=None):
    products = collect.products_from(raw)
    choices = [{"offer": str(p["offerId"]), "name": str(p.get("productName") or p["offerId"]),
                "skus": [{"id": k, "name": str(v.get("name") or k)} for k, v, _ in collect.variants(p)]}
               for p in products]
    if not any(p["skus"] for p in choices):
        raise ValueError("导出文件中没有 SKU，请在商品详情页重新导出。")
    d = ROOT / uuid.uuid4().hex
    atomic(d / "export.json", raw)
    state = {"id": d.name, "phase": "select", "revision": 0, "products": choices,
             "compositionVersion": composition.VERSION}
    if sample:
        state.update(sample=sample["id"], preferredSku=sample.get("preferredSku"))
    studio_trace.log_action(state, "import", "completed")
    save_json(d / "flow.json", state)
    return snapshot(d)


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
        fields = sorted(read(d / "analysis/input.json")["images"])
        s["options"]["dimensions"] = fields
        if s.get("compositionVersion"):
            s["compositionPhotos"] = fields
            s["compositionDefaults"] = composition_defaults(s, reuse_confirmed=s.get("revising", False))
            local_assets = assets(s)
            recipes = {role: {"photos": [{"path": edit["photo"], "sha256": local_assets[edit["photo"]]["sha256"],
                                         "cropPercent": edit["crop"]}]}
                       for role, edit in s["compositionDefaults"].items() if edit["photo"] in local_assets}
            s["materialWarnings"] = composition.check_materials(recipes, local_assets)
    if s["phase"] == "review" and s.get("cardBatch") and not s.get("busy"):
        # Older completed batches used to wait here for a manual verdict.
        complete = all(row["role"] in s.get("cardDigests", {}) for row in s["cards"])
        s["phase"] = "done" if complete else "pending"
    return s


def assets(s):
    manifest = Path(s["manifest"])
    return {field: dict(row, file=str(manifest.parent / row["file"]))
            for row in read(manifest)["assets"] if row["status"] == "ready" for field in row["sourceFields"]}


def sample_loader(state, raw):
    if not state.get("sample"):
        return collect.fetch
    row = next((row for row in sample_products() if row["id"] == state["sample"]), None)
    if row is None:
        return collect.fetch
    folder = SAMPLE_ROOT / row["folder"]
    if (folder / "export.json").read_bytes() != raw or not (folder / "manifest.json").is_file():
        return collect.fetch
    cached = {item["url"]: item for item in read(folder / "manifest.json")["assets"] if item["status"] == "ready"}

    def load(url, offer):
        collect.image_url(url)
        if item := cached.get(url):
            path = folder / item["file"]
            if path.is_file() and path.resolve().is_relative_to((folder / "images").resolve()):
                data = path.read_bytes()
                if sha(data) == item["sha256"]:
                    return data
        return collect.fetch(url, offer)

    return load


def materialize(d, s, body):
    raw = (d / "export.json").read_bytes()
    _, p = collect.select([(str(p["offerId"]), p) for p in collect.products_from(raw)], body["offer"], "商品")
    sku, variant, idx = collect.select(collect.variants(p), body["sku"], "SKU")
    if not variant.get("_skuImage"):
        raise ValueError("该 SKU 缺少规格实拍，请在采集插件中补齐后导入。")
    loader = sample_loader(s, raw)
    manifest, report = collect.ingest(raw, p, sku, variant, idx, d / "collected", loader=loader)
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
    version = body.get("compositionVersion") or s.get("compositionVersion")
    if version is not None and version != composition.VERSION:
        raise ValueError("实拍合成版本无效，请刷新工作台。")
    approved = {key: s["facts"][key] for key in keys}
    if version == composition.VERSION:
        input_fields = read(d / "analysis/input.json")["images"]
        photos = {field: asset for field, asset in assets(s).items() if field in input_fields}
        design = ozon_library.select(d / "analysis", approved, photos=photos)
    else:
        design = ozon_library.select(d / "analysis", approved)
    return dict(phase="references", factKeys=keys, ozonReference=design,
                compositionVersion=version)


def plan(d, s, body):
    out = d / "analysis"
    keys = body["keys"]
    facts = read(out / "candidates.json")["facts"]
    if not isinstance(keys, list) or any(k not in facts or facts[k]["status"] != "candidate"
                                          or k not in set.union(*analysis.ROLES.values()) for k in keys):
        raise ValueError("仅可采用有证据且适用于成图的候选项。")
    compose = s.get("compositionVersion") == composition.VERSION
    approved = {key: facts[key] for key in keys}
    roles = analysis.listing_roles(approved) if compose else analysis.SIX_ROLES
    if not all(set(keys) & allowed for allowed in roles.values()):
        raise ValueError("套图需要品名或外观、细节、本体尺寸和用途的直接证据。请返回选材补充实拍。")
    review = {"candidateSha256": sha((out / "candidates.json").read_bytes()), "approvedKeys": sorted(set(keys))}
    review["cardCount"] = 6
    if compose:
        review["compositionVersion"] = composition.VERSION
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
    styles = body.get("styleLayouts", {})
    if (not isinstance(styles, dict) or any(
            role not in roles or not isinstance(layout, str) or layout not in analysis.STYLE_LAYOUTS
            or layout not in reference.get("selections", {}).get(role, {}).get("layouts", ["top"])
            for role, layout in styles.items())):
        raise ValueError("请从当前 Ozon 参考图支持的版式中选择。")
    if styles:
        reference["layoutStyles"] = reference.get("layoutStyles", {}) | styles
    reference.update(rules={key: value.strip() for key, value in rules.items()}, photoLayouts=modes)
    review["ozonReference"] = reference
    rev = out / "review.json"
    if (out / "planner-run.json").exists():
        (out / "planner-run.json").rename(d / ("planner-" + uuid.uuid4().hex + ".json"))
        (out / "storyboard-review.json").unlink(missing_ok=True)
    save_json(rev, review)
    analysis.storyboard(SimpleNamespace(out=out, review=rev, general_product=True, six_cards=True))
    cards = read(out / "storyboard.json")["cards"]
    photos = set(read(out / "input.json")["images"])
    options = {r["role"]: sorted(photos.intersection(src for k in r["factKeys"] for src in facts[k]["sources"]))
               for r in cards}
    options["dimensions"] = sorted(photos)
    # A drawing reference can be useful without proving the card's wording or measurements.
    selected_details = {f"detailImages[{index}]" for index in s.get("selectedDetails", [])} & photos
    photos, crops = {}, {}
    for row in cards:
        role = row["role"]
        if compose:
            subject = s["skuField"]
            proposed = row.get("subjectField")
            crop = row.get("subjectCrop")
            if not proposed and not valid_crop(crop):
                proposed, crop = row.get("photoField"), row.get("crop")
            if proposed and proposed != subject:
                if proposed in selected_details and valid_crop(crop):
                    subject = proposed
                else:
                    crop = None
            row["displayFact"] = row.get("displayFact") if row.get("displayFact") in row["factKeys"] else row["factKeys"][0]
            photos[role] = subject
            crops[role] = {"field": subject, "bounds": crop if valid_crop(crop) else [0, 0, 100, 100]}
            continue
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
    return composition.valid_crop(crop)


def composition_defaults(state, *, reuse_confirmed=False):
    sku = state["skuField"]
    proposals = state.get("photos", {})
    crops = state.get("photoCrops", {})
    selected = {f"detailImages[{i}]" for i in state.get("selectedDetails", [])}
    defaults = {}
    for row in state["cards"]:
        role = row["role"]
        proposal = proposals.get(role)
        confirmed = bool(proposal and (proposal in selected or
                         reuse_confirmed and row.get("subjectField") == proposal))
        field = proposal if confirmed else sku
        crop = crops.get(role, {})
        bounds = crop["bounds"] if crop.get("field") == field and valid_crop(crop.get("bounds")) else [0, 0, 100, 100]
        presentation = row.get("presentation")
        if role in composition.PRESENTATIONS and not (confirmed or proposal == sku):
            presentation = "usage" if role == "function" else "static"
        defaults[role] = {
            "photo": field, "crop": bounds, "sameSku": confirmed,
            "presentation": presentation, "contextConfirmed": confirmed or proposal == sku,
        }
    return defaults


def subject_controls(row, edit, field, crop, sku, available):
    if field not in available or (field != sku and edit.get("sameSku") is not True):
        raise ValueError("请确认所选照片确实对应当前 SKU。")
    if not valid_crop(crop):
        raise ValueError("请填写有效的商品裁切范围。")
    revision = {"subjectField": field, "subjectCrop": crop, "background": edit.get("background", "local")}
    fact = edit.get("displayFact") or row.get("displayFact")
    if fact is not None:
        if fact not in row.get("factKeys", []):
            raise ValueError("请选择本图位已核准的展示事实。")
        revision["displayFact"] = fact
    if revision["background"] not in {"local", "model"} or revision["background"] == "model" and row["role"] not in composition.SCENES:
        raise ValueError("只有功能图和场景图可选择 AI 背景。")
    if role := composition.PRESENTATIONS.get(row["role"]):
        fallback = "usage" if row["role"] == "function" else "static"
        presentation = edit.get("presentation") or fallback
        if presentation not in role:
            raise ValueError("图位展示方式无效。")
        needs_photo = presentation == "action" or (presentation == "environment" and revision["background"] != "model")
        if needs_photo and edit.get("contextConfirmed") is not True:
            raise ValueError("请核对裁切内确实能看到动作或使用环境，或切换到静态展示。")
        revision["presentation"] = presentation
        if presentation in composition.FALLBACK_COPY:
            title = composition.FALLBACK_COPY[presentation]
            if edit["copy"] != title:
                revision.update(copyRu=title, copyStyles=["headline"])
    if row["role"] == "detail":
        revision["callouts"] = composition.detail_labels(edit.get("callouts", []), edit["copy"])
    if row["role"] == "selling_point" and (second := edit.get("secondPhoto")):
        second_field = second.get("field")
        labels = edit.get("panelLabels", [])
        if (second_field not in available or (second_field != sku and edit.get("sameSku") is not True)
                or not valid_crop(second.get("crop")) or len(labels) != 2
                or any(not isinstance(text, str) or not 1 <= len(text) <= 35
                       or text.lower() not in edit["copy"].lower() for text in labels)):
            raise ValueError("对比图需要两张已确认的同款素材和文案中已有的状态标签。")
        revision.update(secondPhoto={"field": second_field, "crop": second["crop"]}, panelLabels=labels)
    return revision


def edit_composed_card(row, edit, sku, available):
    copy = edit.get("copy", row["copyRu"]).strip()
    if not 1 <= len(copy.splitlines()) <= 3 or any(not line.strip() or len(line) > 65 for line in copy.splitlines()):
        raise ValueError("每张卡可填写 1 至 3 行俄语，每行最多 65 个字符。")
    styles = edit.get("copyStyles")
    if styles is None and copy == row["copyRu"]:
        styles = row.get("copyStyles")
    draft = row | {"copyRu": copy, "copyStyles": styles}
    analysis.validate_copy_styles(draft)
    field = edit.get("photo") or row.get("subjectField") or sku
    crop = edit.get("crop") or row.get("subjectCrop") or [0, 0, 100, 100]
    settings = subject_controls(row, edit | {"copy": copy}, field, crop, sku, available)
    return draft | settings


def confirm(d, s, body):
    out = d / "analysis"
    changes, pictures, crops = {}, {}, {}
    compose = s.get("compositionVersion") == composition.VERSION
    available = read(out / "input.json")["images"] if compose else {}
    for r in s["cards"]:
        role = r["role"]
        edit = body["cards"][role]
        if compose:
            try:
                updated = edit_composed_card(r, edit, s["skuField"], available)
            except ValueError as exc:
                raise ValueError(f"{card_name(r)}：{exc}") from exc
            field, crop = updated["subjectField"], updated["subjectCrop"]
            if field is not None:
                pictures[role] = field
                crops[role] = {"field": field, "bounds": crop}
            changes[role] = {key: value for key, value in updated.items() if r.get(key) != value
                             and key not in {"role", "factKeys", "visualFeatures", "purpose"}}
            if updated.get("displayFact"):
                changes[role]["displayFact"] = updated["displayFact"]
            comp = edit["composition"].strip()
            if not comp or len(comp) > 1400:
                raise ValueError("请填写每张卡的构图说明（最多 1400 字）。")
            changes[role]["compositionZh"] = comp
            continue
        copy = edit["copy"].strip()
        comp = edit["composition"].strip()
        if not 1 <= len(copy.splitlines()) <= 3 or any(not line.strip() or len(line) > 65 for line in copy.splitlines()):
            raise ValueError("每张卡可填写 1 至 3 行俄语，每行最多 65 个字符。")
        copy_styles = edit.get("copyStyles", analysis.default_copy_styles(role, copy))
        analysis.validate_copy_styles({"role": role, "copyRu": copy, "copyStyles": copy_styles})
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
        changes[role] = dict(copyRu=copy, copyStyles=copy_styles, compositionZh=comp, sourceFields=fields)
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
    def translating():
        s["activeAction"] = "translate"
        save_json(d / "flow.json", s)

    board_file = d / "analysis/storyboard.json"
    board_raw = board_file.read_bytes()
    board_sha = sha(board_raw)
    board = json.loads(board_raw)
    if not s.get("cardBatch"):
        cards = card_generation.prepare(d / "analysis", s, board, assets(s), on_translate=translating)
        batch = d / "card-generations" / uuid.uuid4().hex
        _, facts = analysis.approved(d / "analysis", d / "analysis/review.json")
        atomic(batch / "storyboard.json", board_raw)
        save_json(batch / "facts.json", facts)
        save_json(batch / "requests.json", {"storyboardSha256": board_sha, "cards": cards})
        s.update(cardBatch=batch.name, cardAttempts={}, cardDigests={}, cardReviews={}, cardHints={}, cardOverrides={})
    batch = d / "card-generations" / s["cardBatch"]
    plan = read(batch / "requests.json")
    if plan["storyboardSha256"] != board_sha:
        raise ValueError("分镜已更新，请返回分镜开始新一轮生成。")
    cards = plan["cards"]
    # Preserve requests already submitted under the old protocol. Only new submissions need new prompts.
    unsent = [role for role, card in cards.items() if card.get("layout") not in {"model", "composed"}
              and role not in s["cardDigests"]
              and not (batch / f"{role}-{s['cardAttempts'].get(role, 0)}" / "result.json").exists()]
    if unsent:
        cards.update(card_generation.prepare(d / "analysis", s, read(board_file), assets(s), roles=unsent, on_translate=translating))
        save_json(batch / "requests.json", plan)
    if board.get("compositionVersion"):
        updated = cards | s.get("cardOverrides", {})
        recipes = {role: item["composition"] for role, item in updated.items() if item["layout"] == "composed"}
        save_json(batch / "material-checks.json", composition.check_materials(recipes, assets(s)))
    s.update(phase="pending", activeAction="generate", autoRecover=False)
    save_json(d / "flow.json", s)
    for role, card in cards.items():
        if role in s["cardDigests"]:
            continue
        folder = batch / f"{role}-{s['cardAttempts'].get(role, 0)}"
        card = s.get("cardOverrides", {}).get(role, card)
        if (folder / "attempt.json").is_file():
            card = read(folder / "attempt.json")
        elif card.get("layout") == "model" and not card.get("referencePolicy") and not (folder / "result.json").exists():
            card = card_generation.prepare(d / "analysis", s, board, assets(s), roles=[role],
                                           on_translate=translating)[role]
            save_json(folder / "attempt.json", card)
        row = next(row for row in board["cards"] if row["role"] == role)
        row = card.get("row", row)
        s["currentCard"] = card_name(row)
        save_json(d / "flow.json", s)
        previous = read(folder / "result.json") if (folder / "result.json").exists() else {}
        if previous.get("state") != "delivered":
            composed = card["layout"] == "composed"
            remote = folder / "background" if composed else folder
            background = None
            if composed:
                save_json(folder / "attempt.json", card)
            if (not composed or card["payload"]) and not request_card(d, s, role, remote, card["payload"]):
                status = read(remote / "result.json")["state"]
                if status in {"awaiting_original_result", "lookup_error", "unconfirmed", "prepared"}:
                    return dict(phase="pending", autoRecover=status == "awaiting_original_result",
                                message=f"{s['currentCard']}等待接口交付。")
                return dict(phase="failed", failedCard=role, message=f"{s['currentCard']}生成失败（{status}）。")
            if composed:
                studio_trace.log_action(s, "compose_card", "started", card=role, ai=False)
                save_json(d / "flow.json", s)
                if card["payload"]:
                    delivered = read(remote / "result.json")
                    path = remote / delivered["file"]
                    if sha(path.read_bytes()) != delivered["sha256"]:
                        raise ValueError("背景文件校验失败。")
                    with Image.open(path) as image:
                        background = image.convert("RGB")
                report = card_generation.compose_attempt(folder, card, row, assets(s), background)
                if background:
                    report["events"] = delivered.get("events", [])
                    report["backgroundSha256"] = delivered["sha256"]
                save_json(folder / "result.json", report)
                studio_trace.log_action(s, "compose_card", "completed", card=role, ai=False)
        report = read(folder / "result.json")
        if (report["state"] != "delivered" or report["request"] != card["payload"]
                or sha((folder / report["file"]).read_bytes()) != report["sha256"]):
            raise ValueError("生成结果与本图位的请求不一致。")
        if card.get("locateDimensions"):
            s["currentCard"] = "定位商品尺寸线"
            save_json(d / "flow.json", s)
            card_generation.locate_dimensions(folder, row, card, report)
        s["cardDigests"][role] = report["sha256"]
        save_json(d / "flow.json", s)
    s["currentCard"] = "打包套图"
    save_json(d / "flow.json", s)
    return dict(phase="done", message="")


def retry_cards(d, s, body):
    role = s["failedCard"]
    if body.get("local") is True:
        override_composition(d, s, role, body)
    s["cardAttempts"][role] = s["cardAttempts"].get(role, 0) + 1
    return generate(d, s, body)


def diagnostic(exc, stage):
    error = {"stage": stage, "errorClass": type(exc).__name__}
    metadata = exc.record if isinstance(exc, NervError) else {}
    if status := getattr(exc, "code", None) or metadata.get("httpStatus"):
        error["httpStatus"] = status
    if request_id := safe_id(getattr(exc, "request_id", None) or metadata.get("requestId")):
        error["requestId"] = request_id
    if code := safe_id(metadata.get("code") or metadata.get("error")):
        error["code"] = code
    return error


def request_card(task, state, role, folder, payload):
    result_file = folder / "result.json"
    action = "image_lookup" if result_file.is_file() else "image_request"
    studio_trace.log_action(state, action, "started", card=role, ai=True)
    save_json(task / "flow.json", state)
    try:
        delivered = submit_reference(payload, folder, basename="visual")
    except (ValueError, KeyError, OSError, TypeError, NervError) as exc:
        error = diagnostic(exc, "request" if result_file.is_file() else "preflight")
        attempt = folder.parent if folder.name == "background" else folder
        save_json(attempt / "generation-error.json", error)
        studio_trace.log_action(state, action, "failed", card=role, error=error, ai=True)
        raise
    report = read(result_file)
    service_state = report.get("state")
    waiting = service_state in {"awaiting_original_result", "lookup_error", "unconfirmed", "prepared"}
    details = {key: value for key, value in (report.get("events") or [{}])[-1].items()
               if key in {"httpStatus", "requestId", "errorCode", "errorClass"} and value is not None}
    studio_trace.log_action(state, action, "completed" if delivered else "pending" if waiting else "failed",
                            card=role, serviceState=service_state, service=details, ai=True)
    save_json(task / "flow.json", state)
    return delivered


def tracked_stage(d, state, action, fn, body):
    state["activeAction"] = action
    studio_trace.log_action(state, action, "started")
    save_json(d / "flow.json", state)
    try:
        state.update(fn(d, state, body))
    except (ValueError, KeyError, OSError, TypeError, NervError) as exc:
        studio_trace.log_action(state, action, "failed", error=diagnostic(exc, action))
        raise
    studio_trace.log_action(state, action, "completed")
    save_json(d / "flow.json", state)


def card_name(row):
    return "补充展示图" if row.get("purpose") == "alternate" else card_generation.NAMES[row["role"]]


def card_folder(d, state, role):
    if role not in state.get("cardDigests", {}) or not re.fullmatch(r"[a-z_]+", role):
        raise ValueError("找不到此待审核图位。")
    return d / "card-generations" / state["cardBatch"] / f"{role}-{state['cardAttempts'].get(role, 0)}"


def preview_file(d, state, role):
    folder = card_folder(d, state, role)
    path = folder / "preview.png"
    report = read(folder / "result.json")
    if report["sha256"] != state["cardDigests"][role] or sha(path.read_bytes()) != report["previewSha256"]:
        raise ValueError("待审核图位的文件校验失败。")
    return path


def preview_source(d, state, role):
    from .suite import png_bytes

    folder = card_folder(d, state, role)
    report = read(folder / "result.json")
    photos = report["composition"]["photos"]
    if not photos:
        raise ValueError("这个图位使用核准规格绘制。")
    source = photos[0]
    return png_bytes(composition.photo(source, source["cropPercent"], assets(state)))


def override_composition(d, s, role, body):
    batch = d / "card-generations" / s["cardBatch"]
    attempt = batch / f"{role}-{s['cardAttempts'].get(role, 0)}" / "attempt.json"
    request = read(attempt) if attempt.is_file() else read(batch / "requests.json")["cards"][role]
    if request["layout"] != "composed":
        raise ValueError("此图位没有本地合成设置。")
    crop = body.get("crop")
    if crop is not None:
        if not request["sources"]:
            raise ValueError("独立规格卡无需调整照片裁切。")
        if not valid_crop(crop):
            raise ValueError("请填写有效的裁切范围。")
        request["sources"][0]["cropPercent"] = crop
        request["composition"]["photos"][0]["cropPercent"] = crop
    if body.get("local") is True:
        request["payload"] = {}
    s.setdefault("cardOverrides", {})[role] = request


def archived_suite(d, state, board_sha):
    manifests = sorted((d / "suites").glob("*/suite-manifest.json"),
                       key=lambda path: path.stat().st_mtime, reverse=True)
    for path in [*manifests, d / "suite-final/suite-manifest.json"]:
        if not path.is_file():
            continue
        manifest = read(path)
        cards = manifest.get("cards", [])
        if (manifest.get("storyboardSha256") == board_sha and manifest.get("skuId") == state["sku"]
                and manifest.get("offerId") == state["offer"] and cards
                and cards[0].get("imageSha256") == state.get("digest")
                and all(card["file"] in ARTIFACT_FILES and card["file"].endswith(".png")
                        and (path.parent / card["file"]).is_file() for card in cards)
                and (path.parent / "overview.png").is_file()):
            return path, cards
    raise ValueError("找不到与当前分镜和已审核底图对应的归档成图。")


def ensure_suite(d, s):
    if pinned := s.get("suiteVersion"):
        return suite_by_version(d, pinned)
    board_raw = (d / "analysis/storyboard.json").read_bytes()
    board_sha = sha(board_raw)
    board = json.loads(board_raw)
    archived = None
    selection = {"board": board_sha, "build": RENDER_BUILD}
    if s.get("cardBatch"):
        files = SIX_FILES if len(board["cards"]) == len(SIX_FILES) else ("01-product.png", *FILES[1:])
        selection.update(base=s["cardDigests"], batch=s["cardBatch"], photos=s["photos"], crops=s.get("photoCrops", {}))
        if board.get("compositionVersion"):
            selection["approvedPreviews"] = {role: item["sha256"] for role, item in s.get("cardReviews", {}).items()}
    else:
        # Repackage saved pixels and provenance for completed tasks that predate per-card generation.
        archived, cards = archived_suite(d, s, board_sha)
        files = [card["file"] for card in cards]
        selection["archive"] = sha(archived.read_bytes())
    version = sha(json.dumps(selection, sort_keys=True).encode("ascii"))
    destination = d / "suites" / version
    artifacts = (*files, "overview.png", "suite-manifest.json", "suite.zip")
    if all((destination / name).is_file() for name in artifacts):
        return destination

    with suite_guard:
        if all((destination / name).is_file() for name in artifacts):
            return destination
        destination.parent.mkdir(exist_ok=True)
        with TemporaryDirectory(prefix="render-", dir=destination.parent) as tmp:
            staging = Path(tmp) / version
            if archived:
                staging.mkdir()
                for card in cards:
                    raw = (archived.parent / card["file"]).read_bytes()
                    if sha(raw) != card["sha256"]:
                        raise ValueError("归档成图校验失败。")
                    (staging / card["file"]).write_bytes(raw)
                shutil.copyfile(archived, staging / archived.name)
                shutil.copyfile(archived.parent / "overview.png", staging / "overview.png")
            else:
                batch = d / "card-generations" / s["cardBatch"]
                plan = read(batch / "requests.json")
                if plan["storyboardSha256"] != board_sha:
                    raise ValueError("生成记录与本次分镜不符。")
                frames = card_generation.frames(batch, s, board, plan["cards"], files)
                metadata = {"stage": "final", "storyboardSha256": board_sha, "renderBuild": RENDER_BUILD,
                            "batch": s["cardBatch"], "traceSchemaVersion": studio_trace.TRACE_VERSION}
                if "ozonReference" in board:
                    metadata["ozonReference"] = board["ozonReference"]
                approved_pngs = None
                if all(item["layout"] == "composed" for item in plan["cards"].values()):
                    approved_pngs = {filename: preview_file(d, s, row["role"]).read_bytes()
                                     for filename, row in zip(files, board["cards"], strict=True)}
                write_frames(staging, s["offer"], s["sku"], frames, encoded_frames=approved_pngs, **metadata)
            with zipfile.ZipFile(staging / "suite.zip", "w") as archive:
                for name in artifacts[:-1]:
                    archive.write(staging / name, name)
                studio_trace.archive_trace(archive, d, s, version)
            if destination.exists():
                destination.rename(destination.with_name("incomplete-" + uuid.uuid4().hex))
            staging.rename(destination)
    return destination


def suite_by_version(d, version):
    if not isinstance(version, str) or not re.fullmatch(r"[0-9a-f]{64}", version):
        raise ValueError("套图版本编号无效。")
    folder = d / "suites" / version
    if not folder.resolve().is_relative_to((d / "suites").resolve()) or not (folder / "suite-manifest.json").is_file():
        raise FileNotFoundError("找不到指定套图版本。")
    return folder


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
            for key in ("cardBatch", "cardDigests", "cardAttempts", "currentCard", "failedCard", "suiteVersion"):
                s.pop(key, None)
            s.update(phase="board", revising=True, revision=s["revision"] + 1, busy=False, message="")
            studio_trace.log_action(s, action, "completed")
            save_json(d / "flow.json", s)
            return snapshot(d)
        if action == "back" and s["phase"] in ("facts", "references", "board", "planned", "failed", "pending"):
            target = {"facts": "assets", "references": "facts", "board": "facts", "planned": "board", "failed": "board", "pending": "board"}[s["phase"]]
            if s["phase"] == "board" and s.get("ozonReference"):
                target = "references"
            for key in ("cardBatch", "cardDigests", "cardAttempts", "currentCard", "failedCard", "suiteVersion"):
                s.pop(key, None)
            # A revised plan gets its own immutable model request directory.
            s.update(phase=target, revision=s["revision"]+1, busy=False, message="")
            if target in ("facts", "references"):
                (d / "analysis/storyboard-review.json").unlink(missing_ok=True)
            studio_trace.log_action(s, action, "completed")
            save_json(d / "flow.json", s)
            return snapshot(d)
        if PHASE.get(action) != s["phase"]:
            raise ValueError("请按当前步骤操作。")
        s.update(busy=True, activeAction=action, revision=s["revision"]+1, message="", operationId=uuid.uuid4().hex)
        role = s.get("failedCard") if action == "retry_cards" else None
        studio_trace.log_action(s, action, "started", **({"card": role} if role else {}))
        running.add(d.name)
        save_json(d / "flow.json", s)
        threading.Thread(target=work, args=(d, dict(s), action, body), daemon=True).start()
        return s


def default_board_edits(s):
    crops = s.get("photoCrops", {})
    edits = {row["role"]: {"copy": row["copyRu"], "copyStyles": row["copyStyles"],
                           "composition": row["compositionZh"],
                           "photo": s["photos"].get(row["role"]),
                           "crop": crops.get(row["role"], {}).get("bounds")} for row in s["cards"]}
    if s.get("compositionVersion"):
        for role, defaults in composition_defaults(s).items():
            edits[role].update(defaults)
    return {"cards": edits}


def automatic_draft(d, s, body):
    tracked_stage(d, s, "analyze", extract, body)
    keys = [key for key in set.union(*analysis.SIX_ROLES.values()) if s["facts"][key]["status"] == "candidate"]
    tracked_stage(d, s, "references", reference_step,
                  {"keys": sorted(keys), "compositionVersion": body.get("compositionVersion")})
    design = s["ozonReference"]
    tracked_stage(d, s, "plan", plan, {"keys": s["factKeys"], "designRules": design["rules"],
                                     "photoLayouts": design["photoLayouts"]})
    tracked_stage(d, s, "confirm", confirm, default_board_edits(s))
    return generate(d, s, {})


def work(d, s, action, body):
    requested = action
    outcome = "completed"
    details = {}
    try:
        if action == "collect_recommend":
            tracked_stage(d, s, "collect", materialize, body)
            tracked_stage(d, s, "recommend", recommend, body)
        elif action == "recommend" and "details" in body:
            previous = body["details"]
            if not isinstance(previous, list) or any(type(i) is not int or i not in s["details"] for i in previous):
                raise ValueError("所选图片不在当前 SKU 素材中。")
            s["selectedDetails"] = list(dict.fromkeys(previous))
        if action == "auto_generate":
            s.update(automatic_draft(d, s, body))
        elif action == "confirm_generate":
            tracked_stage(d, s, "confirm", confirm, body)
            s.update(OPS["generate"](d, s, body))
        elif action != "collect_recommend":
            s.update(OPS[action](d, s, body))
        if s["phase"] == "done":
            studio_trace.log_action(s, requested, "completed")
            try:
                ensure_suite(d, s)
            except Exception:
                s["history"].pop()
                s["phase"] = "pending"
                raise
    except Exception as exc:
        outcome = "failed"
        details["error"] = diagnostic(exc, s.get("activeAction", action))
        s["message"] = str(exc)[:400] if isinstance(exc, ValueError) else "当前步骤失败，请检查素材、模型配置与网络后重试。"
    finally:
        with guard:
            if outcome == "completed" and s["phase"] in ("pending", "failed"):
                outcome = s["phase"]
            if s["phase"] != "done" or outcome != "completed":
                studio_trace.log_action(s, requested, outcome, **details)
            s.pop("activeAction", None)
            s.pop("operationId", None)
            s.update(busy=False, revision=s["revision"]+1)
            save_json(d / "flow.json", s)
            running.discard(d.name)
