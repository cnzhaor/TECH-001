"""Import a 1688 collector export and materialize the images for one SKU."""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import warnings
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image, UnidentifiedImageError

MAX_BYTES = 32 * 1024 * 1024


def sha(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            tmp.close()
            os.replace(name, path)
        finally:
            name.unlink(missing_ok=True)


def save_json(path, obj):
    atomic(path, (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode())


def products_from(raw):
    parsed = json.loads(raw.decode("utf-8-sig"))
    products = parsed if isinstance(parsed, list) else [parsed]
    if not products:
        raise ValueError("商品列表为空")
    for p in products:
        if not isinstance(p, dict) or not re.fullmatch(r"[0-9]+", str(p.get("offerId", ""))):
            raise ValueError("商品缺少有效的 offerId，请使用题包插件导出的 JSON")
        for key in ("images", "detailImages", "skuList"):
            if p.get(key) is not None and not isinstance(p[key], list):
                raise ValueError(f"{key} 应为数组")
        if any(not isinstance(s, dict) for s in p.get("skuList") or []):
            raise ValueError("skuList 包含无效条目")
    return products


def sku_key(sku, index):
    for field in ("_skuId", "skuId", "specId"):
        value = sku.get(field)
        if value is not None and str(value).strip():
            return str(value)
    return f"row-{index + 1}"


def variants(p):
    return [(sku_key(s, i), s, i) for i, s in enumerate(p.get("skuList") or [])]


def select(rows, key, label):
    matches = [r for r in rows if key is None or r[0] == key]
    if len(matches) != 1:
        raise ValueError(f"{label}匹配到 {len(matches)} 条，请用 --list 查看并指定")
    return matches[0]


def collect_refs(p, chosen, sku_index, all_skus=False):
    refs = {}
    def add(value, field):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} 包含空值或无效图片 URL")
        url = value.strip()
        if url.startswith("//"):
            url = "https:" + url
        refs.setdefault(url, []).append(field)
    if all_skus:
        for _, variant, i in variants(p):
            if variant.get("_skuImage"):
                add(variant["_skuImage"], f"skuList[{i}]._skuImage")
    elif chosen and chosen.get("_skuImage"):
        add(chosen["_skuImage"], f"skuList[{sku_index}]._skuImage")
    for field in ("images", "detailImages"):
        for i, url in enumerate(p.get(field) or []):
            add(url, f"{field}[{i}]")
    return refs


def image_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (parts.scheme not in ("http", "https") or parts.username is not None
            or parts.password is not None or parts.port not in (None, 80, 443)
            or not any(host == domain or host.endswith("." + domain)
                       for domain in ("alicdn.com", "1688.com", "alibaba.com"))):
        raise ValueError("素材 URL 非受支持的 1688/阿里图片地址")
    return url


class ImageRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, image_url(newurl))


def fetch(url, offer):
    request = Request(image_url(url), headers={
        "User-Agent": "Mozilla/5.0", "Referer": f"https://detail.1688.com/offer/{offer}.html",
    })
    with build_opener(ImageRedirect()).open(request, timeout=25) as response:
        return response.read(MAX_BYTES + 1)


def inspect_image(data):
    if len(data) > MAX_BYTES:
        raise ValueError("图片超过 32 MiB")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(io.BytesIO(data)) as image:
            fmt = image.format
            width, height = image.size
            image.verify()
        with Image.open(io.BytesIO(data)) as image:
            image.load()
    return fmt.lower(), width, height


def ingest(raw, product, key, sku, index, out, download=True, loader=fetch, all_skus=False):
    offer = str(product["offerId"])
    digest = sha(raw)
    root = out / offer / digest / ("all-skus" if all_skus else sha(key.encode()))
    source = out / "raw" / (digest + ".json")
    atomic(source, raw)
    manifest = root / "manifest.json"
    old = {}
    if manifest.exists():
        old = {a["url"]: a for a in json.loads(manifest.read_bytes())["assets"]}
    refs = collect_refs(product, sku, index, all_skus)
    entries = []
    snapshot = {k: product.get(k) for k in (
        "offerId", "sourceUrl", "collectedAt", "productName", "description", "sourceCategory",
        "priceMinCny", "priceMaxCny")}
    snapshot.update({"skuKey": key, "selectedSku": sku, "skuSourceIndex": index,
                     "packaging": {k: product.get(k) for k in ("packageDimensions", "packageSize", "weight_g")},
                     "rawSha256": digest, "rawPath": source.relative_to(out).as_posix()})
    if all_skus:
        snapshot.update({"skuKey": None, "selectedSku": None, "skuList": product.get("skuList") or []})
    save_json(root / "product.json", snapshot)
    def checkpoint(status):
        report = {"schemaVersion": 1, "offerId": offer, "skuKey": key,
                  "status": status, "ready": sum(a["status"] == "ready" for a in entries),
                  "total": len(refs), "assets": entries}
        save_json(manifest, report)
        return report

    for url, fields in refs.items():
        entry = {"assetId": sha(url.encode()), "url": url, "sourceFields": fields,
                 "scope": "selected_sku" if any(f.startswith("skuList[") for f in fields)
                 else "product_shared_review_required", "status": "pending"}
        if all_skus:
            indices = [int(match.group(1)) for field in fields
                       if (match := re.fullmatch(r"skuList\[(\d+)\]\._skuImage", field))]
            entry["skuKeys"] = [sku_key(product["skuList"][i], i) for i in indices]
            if indices:
                entry["scope"] = "sku_linked"
        entries.append(entry)
        cached = old.get(url, {})
        if cached.get("status") == "ready":
            cached_file = cached["file"].replace("\\", "/")
            path = root / cached_file
            if path.is_file() and sha(path.read_bytes()) == cached["sha256"]:
                entry.update(cached, file=cached_file)
                continue
        if not download:
            continue
        try:
            data = loader(url, offer)
            fmt, width, height = inspect_image(data)
            checksum = sha(data)
            file = Path("images") / f"{checksum}.{fmt}"
            atomic(root / file, data)
            entry.update(status="ready", file=file.as_posix(), sha256=checksum,
                         width=width, height=height, bytes=len(data))
        except (ValueError, OSError, HTTPError, URLError, UnidentifiedImageError,
                Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            entry.update(status="failed", error=f"{type(exc).__name__}: {exc.reason if isinstance(exc, URLError) else str(exc)}")
        if download:
            # Keep previously completed entries discoverable after a mid-run interruption.
            processed = {item["url"] for item in entries}
            previous = [item for u, item in old.items() if u in refs and u not in processed]
            current = entries + previous
            save_json(manifest, {"schemaVersion": 1, "offerId": offer, "skuKey": key,
                                 "status": "running", "total": len(refs), "assets": current})
    ready = sum(a["status"] == "ready" for a in entries)
    status = "no_assets" if not entries else ("ready" if ready == len(entries) else
              "partial" if download else "indexed")
    return manifest, checkpoint(status)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("--offer")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--sku")
    selection.add_argument("--all-skus", action="store_true")
    parser.add_argument("--out", type=Path, default=Path("data/collected"))
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--index-only", action="store_true")
    args = parser.parse_args()
    raw = args.input.read_bytes()
    products = products_from(raw)
    if args.list:
        for p in products:
            print(p["offerId"], p.get("productName", ""))
            for key, sku, _ in variants(p):
                print("  ", key, sku.get("name") or sku.get("specDesc") or "")
        return 0
    _, p = select([(str(p["offerId"]), p) for p in products], args.offer, "商品")
    rows = variants(p) or [("unlisted", None, None)]
    key, sku, index = ("all", None, None) if args.all_skus else select(rows, args.sku, "SKU")
    path, result = ingest(raw, p, key, sku, index, args.out, not args.index_only, all_skus=args.all_skus)
    print(f"{result['status']} 图片 {result['ready']}/{result['total']}  {path.resolve()}")
    return 0 if result["status"] in ("ready", "indexed") else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as err:
        sys.exit(str(err))
