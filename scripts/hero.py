"""Run the reference-based TECH-001 listing main image workflow."""

import argparse
import base64
import hashlib
import io
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

if __package__:
    from .collect import atomic, save_json
    from .nerv import DEFAULT_ENV, NervError, NoRedirect, client_from, model_from, read_env, reasoning, safe_id
else:
    from collect import atomic, save_json
    from nerv import DEFAULT_ENV, NervError, NoRedirect, client_from, model_from, read_env, reasoning, safe_id

DEFAULT_FACTS = Path("evidence/1018002071801/6194052738830/facts.json")
DEFAULT_OUTPUT = Path("outputs/1018002071801/6194052738830/hero")
PROMPT = """Create a clean, realistic, unlettered product photograph for an online listing.
Use the reference as evidence of the exact light avocado-green kitchen dish cloth. Show one
cloth laid flat with a soft natural fold, photographed at a slight angle on a pale warm
off-white matte surface. Keep the reference cloth's light plush pile, pale green fruit-shaped
marks with muted purple-brown centers, and small brown stem accents. Preserve the original
palette, visual scale and texture of the print. The cloth must be the only object. Keep its full
silhouette in the frame with no clipped edges. Place it mainly in the lower 70 percent of a
portrait canvas; leave the upper quarter clean pale beige for a separately typeset title.
Soft diffuse daylight, restrained photographic shadow, crisp fibers. Render no words, letters,
numbers, borders, logos, emblems, duplicates, packaging, or other props. Do not reproduce the
original collage or Chinese text."""


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def reference(facts):
    item = next(a for a in facts["referenceAssets"] if a["path"].endswith("._skuImage"))
    raw = Path(item["file"]).read_bytes()
    if sha(raw) != item["sha256"]:
        raise ValueError("首测 SKU 参考图的哈希与事实表不一致")
    return item, raw


def plan_for(facts, reference_item):
    confirmed = {f["id"]: f for f in facts["facts"] if f["status"] == "confirmed"}
    copy = [row for row in facts["russianCopyDraft"] if all(
        fid in confirmed and "hero_copy" in confirmed[fid]["allowedUses"] for fid in row["factIds"]
    )]
    if len(copy) != 2:
        raise ValueError("首图需要经过证据校验的标题和尺寸")
    return {"offerId": facts["offerId"], "skuId": facts["selectedSku"]["skuId"],
            "reference": reference_item, "copy": copy, "backgroundPrompt": PROMPT,
            "layoutReference": {"ozonOfferId": "4057875552", "image": 1},
            "canvas": {"width": 1080, "height": 1440}}


def verify_reasoning(config, model, raw, path):
    client = client_from(config, "REASONING")
    record = {"referenceSha256": sha(raw)}
    try:
        answer, meta = reasoning(client, model, "Reply with exactly NERV_OK.")
        record["text"] = meta | {"answer": answer, "passed": answer == "NERV_OK"}
        if answer != "NERV_OK":
            raise ValueError("Nerv 文本校验未得到预期响应")
        answer, meta = reasoning(
            client, model,
            "Look at the supplied 1688 product photo. In English, describe only the visible "
            "dominant color, repeated pattern, texture and display arrangement in one sentence. "
            "Do not infer dimensions, composition or retail package quantity.",
            ("image/jpeg", raw),
        )
        passed = bool(answer) and all(term in answer.lower() for term in ("green", "cloth"))
        record["vision"] = meta | {"answer": answer, "passed": passed}
        if not passed:
            raise ValueError("Nerv 读图返回需要人工复核")
    except NervError as exc:
        record["failure"] = exc.record
        raise
    finally:
        save_json(path, record)


def multipart(fields, raw):
    boundary = "nerv-" + secrets.token_hex(16)
    parts = []
    for key, value in fields.items():
        parts.extend((f"--{boundary}\r\n".encode(),
                      f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode(),
                      value.encode(), b"\r\n"))
    parts.extend((f"--{boundary}\r\n".encode(),
                  b'Content-Disposition: form-data; name="image"; filename="sku-reference.jpg"\r\n',
                  b"Content-Type: image/jpeg\r\n\r\n", raw, b"\r\n",
                  f"--{boundary}--\r\n".encode()))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def image_bytes(result, allowed_hosts):
    if isinstance(result, bytes):
        return result
    items = result.get("data", [])
    if not items or not isinstance(items[0], dict):
        raise ValueError("生图响应没有可保存的同步结果")
    first = items[0]
    if first.get("b64_json"):
        return base64.b64decode(first["b64_json"], validate=True)
    url = first.get("url")
    if not isinstance(url, str):
        raise ValueError("生图响应缺少图片数据")
    parts = urlsplit(url)
    if (parts.scheme != "https" or parts.hostname not in allowed_hosts
            or parts.username is not None or parts.password is not None):
        raise ValueError("生图结果地址主机未在允许列表内")
    request = Request(url, headers={"Accept": "image/*", "User-Agent": "TECH-001/1.0"})
    with build_opener(NoRedirect()).open(request, timeout=60) as response:
        raw = response.read(48 * 1024 * 1024 + 1)
    if len(raw) > 48 * 1024 * 1024:
        raise ValueError("图片超过安全读取上限")
    return raw


def poll_image(client, record, record_path, *, seconds=180):
    deadline = time.monotonic() + seconds
    path = "images/tasks/" + record["taskId"]
    while time.monotonic() < deadline:
        result, latest = client.request(path, timeout=25)
        status = safe_id(result.get("status"))
        record.update(providerStatus=status, lastPoll=latest)
        save_json(record_path, record)
        if status in {"completed", "succeeded"}:
            return result.get("result") or {"data": [{"url": result.get("image_url")}]}
        if status in {"failed", "cancelled", "expired"}:
            record.update(state="rejected", upstreamStatus=result.get("http_status"))
            save_json(record_path, record)
            raise ValueError("Nerv 已结束异步任务，未返回成图")
        time.sleep(4)
    raise ValueError("Nerv 生图仍处理中，重跑同一命令可按任务 ID 继续查询")


def submit(config, model, plan, raw, output, mode, recover_503=False):
    record_path = output / "image-request.json"
    backdrop = output / "background.png"
    fingerprint = sha(json.dumps([model, mode, plan["reference"]["sha256"], plan["backgroundPrompt"]],
                                 ensure_ascii=False).encode())
    client = client_from(config, "IMAGE")
    pending = False
    if record_path.exists():
        record = json.loads(record_path.read_bytes())
        if (record["fingerprint"] == fingerprint and record["state"] == "complete"
                and backdrop.is_file() and sha(backdrop.read_bytes()) == record["backgroundSha256"]):
            print("复用已生成底图")
            return
        pending = (record["fingerprint"] == fingerprint and record["state"] == "pending"
                   and re.fullmatch(r"[\w-]{1,160}", record.get("taskId") or ""))
        can_recover = (recover_503 and record.get("httpStatus") == 503
                       and record["fingerprint"] != fingerprint and not record.get("taskId"))
        if not pending and record["state"] != "rejected" and not can_recover:
            raise ValueError("该目录已有待确认或不同的生图记录，需先核对服务端结果")
        if not pending and record["fingerprint"] == fingerprint:
            raise ValueError("同一请求已被明确拒绝，请检查接口或请求模式后再试")
    if not pending:
        record = {"state": "submitting", "model": model, "mode": mode, "fingerprint": fingerprint}
        # Claim once with exclusive creation before making the billable call.
        if record_path.exists():
            history = output / "history"
            history.mkdir(exist_ok=True)
            record_path.replace(history / f"image-request-previous-{secrets.token_hex(4)}.json")
        with record_path.open("x", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False)
    try:
        if pending:
            result = poll_image(client, record, record_path)
        elif mode == "responses-image":
            data_url = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
            result, meta = client.request("responses", {
                "model": model, "stream": True, "store": False,
                "input": [{"role": "user", "content": [
                    {"type": "input_text", "text": plan["backgroundPrompt"]},
                    {"type": "input_image", "image_url": data_url},
                ]}],
                "tools": [{"type": "image_generation", "action": "edit", "size": "1024x1536"}],
                "tool_choice": {"type": "image_generation"},
            }, timeout=240)
            record.update(meta | {"responseId": safe_id(result.get("id"))})
            result = {"data": [{"b64_json": item.get("result")} for item in result.get("output", [])
                               if item.get("type") == "image_generation_call" and item.get("result")]}
        elif mode == "edits-json":
            data_url = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
            result, meta = client.request("images/edits", {
                "model": model, "prompt": plan["backgroundPrompt"], "size": "1024x1536",
                "n": 1, "images": [{"image_url": data_url}],
            }, timeout=240)
        elif mode in {"edits-multipart", "edits-async"}:
            body, mime = multipart({"model": model, "prompt": plan["backgroundPrompt"],
                                    "size": "1024x1536", "n": "1"}, raw)
            path = "images/edits/async" if mode == "edits-async" else "images/edits"
            result, meta = client.request(path, body=body, content_type=mime, timeout=240)
        if not pending:
            record.update(meta)
        if not pending and isinstance(result, dict):
            task_id = result.get("task_id") or result.get("id")
            record["taskId"] = task_id if isinstance(task_id, str) and re.fullmatch(r"[\w-]{1,160}", task_id) else None
            status = safe_id(result.get("status"))
            if status in {"pending", "queued", "processing", "in_progress"}:
                record.update(state="pending", providerStatus=status)
                save_json(record_path, record)
                if not record["taskId"]:
                    raise ValueError("生图已受理，响应缺少可查询的任务 ID")
                result = poll_image(client, record, record_path)
        hosts = {urlsplit(config["IMAGE_BASE_URL"]).hostname}
        hosts.update(h.strip() for h in config.get("IMAGE_RESULT_HOSTS", "").split(",") if h.strip())
        # Keep the output size and EXIF orientation. Encode once to the pipeline PNG format.
        generated = image_bytes(result, hosts)
        with Image.open(io.BytesIO(generated)) as source:
            picture = ImageOps.exif_transpose(source).convert("RGB")
        rendered = io.BytesIO()
        picture.save(rendered, "PNG")
        atomic(backdrop, rendered.getvalue())
        record.update(state="complete", backgroundSha256=sha(rendered.getvalue()),
                      width=picture.width, height=picture.height)
    except NervError as exc:
        if record["state"] == "pending":
            record["pollFailure"] = exc.record
        else:
            record.update(exc.record)
            record["state"] = "rejected" if exc.record.get("httpStatus") in {400, 401, 403, 404, 405, 415, 422} else "unconfirmed"
        raise
    except (ValueError, OSError) as exc:
        if record["state"] not in {"pending", "rejected"}:
            record.update(state="unconfirmed", error=type(exc).__name__)
            raise ValueError("已保存生图请求状态，请核对返回格式或任务结果") from None
        if isinstance(exc, ValueError):
            raise
        raise ValueError("已保存生图任务状态，图片结果获取中断") from None
    finally:
        save_json(record_path, record)


def font_path(name, assigned):
    if assigned:
        return Path(assigned)
    if sys.platform == "win32":
        windows_font = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arialbd.ttf"
        if windows_font.is_file():
            return windows_font
    roots = (Path("/System/Library/Fonts/Supplemental"),
             Path("/usr/share/fonts/truetype/dejavu"))
    for root in roots:
        for file in (name, "DejaVuSans-Bold.ttf"):
            if (root / file).is_file():
                return root / file
    raise ValueError("缺少支持西里尔字母的字体，可配置 HERO_FONT")


def local_preview(plan, raw, output):
    # Hand-traced outline of the right-hand hanging cloth in the original 800 px photo.
    source_sha = "0ed6d77a51da9abfe9672931206859903c95ce702342f00ac7db47dbaf9d76ae"
    if sha(raw) != source_sha:
        raise ValueError("该预览裁切仅适用于首测 SKU 的已核验参考图")
    outline = [(688, 83), (696, 91), (702, 117), (716, 151), (730, 189), (741, 221),
               (751, 253), (763, 285), (776, 325), (785, 359), (786, 383), (778, 399),
               (757, 417), (731, 438), (711, 455), (692, 474), (679, 481), (664, 467),
               (652, 452), (631, 431), (617, 413), (615, 389), (617, 365), (621, 340),
               (628, 314), (630, 285), (637, 255), (641, 227), (650, 193), (659, 160),
               (670, 126), (680, 96)]
    with Image.open(io.BytesIO(raw)) as source:
        cloth = source.convert("RGBA")
    mask = Image.new("L", cloth.size)
    ImageDraw.Draw(mask).polygon(outline, fill=255)
    cloth.putalpha(mask.filter(ImageFilter.GaussianBlur(.8)))
    cloth = cloth.crop((608, 79, 795, 486))
    cloth = ImageOps.contain(cloth, (510, 855), Image.Resampling.LANCZOS)
    width, height = plan["canvas"]["width"], plan["canvas"]["height"]
    background = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(background)
    top, bottom = (249, 247, 239), (228, 235, 215)
    for y in range(height):
        t = y / (height - 1)
        draw.line((0, y, width, y), fill=tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    draw.ellipse((117, 338, 945, 1290), fill="#edf0e2", outline="#e4e9d8", width=2)
    x, y = (width - cloth.width) // 2, 361
    shadow = Image.new("L", background.size)
    shadow.paste(cloth.getchannel("A").point(lambda a: a * 44 // 255), (x + 17, y + 21))
    background.paste("#273e27", (0, 0, width, height), shadow.filter(ImageFilter.GaussianBlur(23)))
    background.paste(cloth, (x, y), cloth)
    output.mkdir(parents=True, exist_ok=True)
    png = io.BytesIO()
    background.save(png, "PNG")
    atomic(output / "background.png", png.getvalue())
    save_json(output / "source.json", {
        "kind": "local_reference_composite", "referenceSha256": source_sha,
        "referencePath": plan["reference"]["path"], "outline": outline,
    })


def render(plan, output, config):
    with Image.open(output / "background.png") as source:
        background = source.convert("RGB")
    width, height = plan["canvas"]["width"], plan["canvas"]["height"]
    # Fit without cropping the cloth and fill narrow edges with the source background color.
    background = ImageOps.contain(background, (width, height), Image.Resampling.LANCZOS)
    edge = background.crop((0, 0, background.width, max(1, background.height // 10))).resize((1, 1)).getpixel((0, 0))
    canvas = Image.new("RGB", (width, height), edge)
    canvas.paste(background, ((width - background.width) // 2, (height - background.height) // 2))
    draw = ImageDraw.Draw(canvas)
    font_file = font_path("Arial Bold.ttf", config.get("HERO_FONT"))
    placements = []
    for i, (copy, size, x, y) in enumerate(zip(plan["copy"], (62, 35), (76, 96), (76, 177))):
        font = ImageFont.truetype(str(font_file), size)
        bounds = draw.textbbox((x, y), copy["text"], font=font, anchor="lt")
        if not (60 <= bounds[0] < bounds[2] <= width - 60 and 40 <= bounds[1] < bounds[3] < height * .25):
            raise ValueError("首图文字超出设定版心")
        if i == 1:
            draw.rounded_rectangle((76, 158, bounds[2] + 20, bounds[3] + 16),
                                   radius=24, fill="#dce7ce")
        draw.text((x, y), copy["text"], font=font, anchor="lt", fill="#253627")
        placements.append({"text": copy["text"], "factIds": copy["factIds"], "bounds": list(bounds)})
    result = io.BytesIO()
    canvas.save(result, "PNG")
    atomic(output / "hero.png", result.getvalue())
    thumb = canvas.copy()
    thumb.thumbnail((270, 360))
    preview = io.BytesIO()
    thumb.save(preview, "PNG")
    atomic(output / "preview.png", preview.getvalue())
    save_json(output / "render.json", {"width": width, "height": height, "placements": placements,
                                      "font": font_file.name, "heroSha256": sha(result.getvalue())})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("verify", "generate", "render", "preview-local"))
    parser.add_argument("--facts", type=Path, default=DEFAULT_FACTS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--env", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--reasoning-model")
    parser.add_argument("--image-model")
    modes = ("edits-multipart", "edits-async", "edits-json", "responses-image")
    parser.add_argument("--image-mode", choices=modes)
    parser.add_argument("--recover-503", action="store_true")
    args = parser.parse_args()
    config = read_env(args.env)
    facts = json.loads(args.facts.read_bytes())
    asset, raw = reference(facts)
    plan = plan_for(facts, asset)
    args.out.mkdir(parents=True, exist_ok=True)
    save_json(args.out / "plan.json", plan)
    if args.action == "verify":
        model = model_from(config, "REASONING", args.reasoning_model)
        verify_reasoning(config, model, raw, args.out / "nerv-probes.json")
        print("Nerv 文本和商品读图验证通过")
        return
    if args.action == "generate":
        import fcntl

        probes = args.out / "nerv-probes.json"
        evidence = json.loads(probes.read_bytes()) if probes.exists() else {}
        if (evidence.get("referenceSha256") != asset["sha256"]
                or not evidence.get("vision", {}).get("passed")):
            raise ValueError("请先运行 verify 验证该商品图片")
        model = model_from(config, "IMAGE", args.image_model)
        mode = args.image_mode or config.get("IMAGE_MODE") or "edits-multipart"
        if mode not in modes:
            raise ValueError("未识别的 IMAGE_MODE")
        with (args.out / "image-request.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("该首图正在生成，请等待现有任务") from None
            submit(config, model, plan, raw, args.out, mode, args.recover_503)
    destination = args.out
    if args.action == "preview-local":
        destination = args.out / "local-preview"
        local_preview(plan, raw, destination)
    render(plan, destination, config)
    print(f"主图保存至 {destination / 'hero.png'}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, NervError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
