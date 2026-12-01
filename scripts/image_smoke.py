"""Run the recruiter's single-image smoke test. Subsequent runs only recover the original."""
import argparse
import base64
import json
import re
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener

from .collect import atomic, inspect_image, save_json, sha
from .nerv import NoRedirect, client_from, model_from, read_env, safe_id

OUT = Path("outputs/image-api/flare-2.5-smoke")
PRIVATE = Path(".local/image-api/flare-2.5-smoke")
LIMIT = 32 * 1024 * 1024
opener = build_opener(NoRedirect())


def read(req, limit, timeout):
    try:
        resp = opener.open(req, timeout=timeout)
    except HTTPError as exc:
        resp = exc
    with resp:
        raw = resp.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("response_too_large")
        return resp.status, resp.headers, raw


def image_parameters(config):
    return {"model": model_from(config, "IMAGE", None), "image_size": "1K",
            "n": 1, "response_format": "b64_json"}


def preflight(client, request):
    catalog_url = urljoin(client.base, "/api/v1/nerv-images/catalog/public")
    status, _, raw = read(Request(catalog_url), LIMIT, 30)
    if status != 200:
        raise ValueError("public_catalog_unavailable")
    catalog = json.loads(raw)["data"]
    tiers = (tier for offer in catalog["offers"]
             if offer["model"] == request["model"] and offer["available"] and offer["currency"] == "CNY"
             for tier in offer["tiers"] if tier["id"] == request["image_size"] and tier["selectable"])
    tier = next(tiers, None)
    if tier is None:
        raise ValueError("价格目录中找不到所选模型对应的分辨率档位")
    if Decimal(tier["effective_unit_price"]) > Decimal("0.05"):
        raise ValueError("public_price_changed")
    models, meta = client.models()
    if request["model"] not in [row.get("id") for row in models]:
        raise ValueError("model_missing_from_key_catalog")
    return {"publicCatalogRevision": catalog["revision"], "publicCnyPerImage": tier["effective_unit_price"],
            "modelCheck": meta, "request": request, "startedUtc": datetime.now(timezone.utc).isoformat(),
            "events": [], "state": "prepared"}


def recovery_url(base, state):
    if state.get("receipt"):
        return base + "/images/results/" + state["receipt"] + "?response_format=b64_json"
    lookup_id = "nerv-idem-" + sha(state["idempotencyKey"].strip().encode("utf-8"))
    return base + "/images/requests/" + lookup_id + "?response_format=b64_json"


def run(out=OUT, private=PRIVATE, *, allow_create=False, payload=None, expected_ratio=(1, 1), basename="red-mug"):
    config = read_env()
    client = client_from(config, "IMAGE")
    base = client.base
    auth = {"Authorization": "Bearer " + config["IMAGE_API_KEY"]}
    if payload is None and allow_create:
        payload = image_parameters(config) | {
            "prompt": "A simple red ceramic mug on a white background, studio product photography, no text.",
            "aspect_ratio": "1:1",
        }
    record = out / "result.json"
    state_file = private / "request.json"
    if state_file.exists():
        state = json.loads(state_file.read_bytes())
        record_data = json.loads(record.read_bytes())
        if allow_create and record_data["request"] != payload:
            raise ValueError("existing_request_parameters_differ")
        if record_data["state"] == "delivered":
            if sha((out / record_data["file"]).read_bytes()) != record_data["sha256"]:
                raise ValueError("local_image_hash_mismatch")
            return True
        # Older request files predate configurable endpoints and all came from this server.
        if state.get("baseUrl", "https://www.nervgate.com/v1") != base:
            raise ValueError("请恢复此请求原先的 IMAGE_BASE_URL 后再查询结果")
        post = False
    else:
        if record.exists():
            raise ValueError("existing_report_without_private_state")
        if not allow_create:
            raise ValueError("original_operation_missing")
        record_data = preflight(client, payload)
        state = {"baseUrl": base, "idempotencyKey": "nerv-studio-" + str(uuid.uuid4())}
        save_json(record, record_data)
        save_json(state_file, state)
        post = True
    for attempt in range(9):
        if attempt:
            time.sleep(10)
        if post:
            route = "generations"
            req = Request(base + "/images/generations", data=json.dumps(payload).encode(),
                          headers=auth | {"Content-Type": "application/json", "Idempotency-Key": state["idempotencyKey"]})
            post = False
        else:
            receipt = state.get("receipt")
            route = "results" if receipt else "requests"
            req = Request(recovery_url(base, state), headers=auth)
        event = {"operation": route, "atUtc": datetime.now(timezone.utc).isoformat()}
        if route == "requests":
            event["lookupMethod"] = "sha256"
        record_data["events"].append(event)
        try:
            status, headers, raw = read(req, LIMIT, 180 if route == "generations" else 30)
            event.update(httpStatus=status, requestId=safe_id(headers.get("X-Request-Id")))
            receipt = headers.get("X-Nerv-Image-Receipt", "")
            if re.fullmatch(r"nervr_\d+", receipt):
                state["receipt"] = receipt
                save_json(state_file, state)
            data = json.loads(raw)
            receipt = data.get("receipt_id")
            if isinstance(receipt, str) and re.fullmatch(r"nervr_\d+", receipt):
                state["receipt"] = receipt
                save_json(state_file, state)
            event.update(status=safe_id(data.get("status")), billingStatus=safe_id(data.get("billing_status")))
            error = data.get("error") or {}
            if isinstance(error, dict):
                event["errorCode"] = safe_id(error.get("code") or error.get("type"))
            if data.get("needs_review") or data.get("status") in {"failed", "needs_review"}:
                record_data["state"] = data.get("status") if not data.get("needs_review") else "needs_review"
                break
            if status == 200 and not error and data.get("data") and data.get("status") != "processing":
                items = data["data"]
                if not isinstance(items, list) or len(items) != 1:
                    raise ValueError("unexpected_result_count")
                item = items[0]
                if item.get("b64_json"):
                    image = base64.b64decode(item["b64_json"], validate=True)
                else:
                    url = urljoin(base + "/", item["url"])
                    parts = urlsplit(url)
                    if parts.scheme != "https" or parts.netloc != urlsplit(base).netloc:
                        raise ValueError("review_result_host")
                    code, _, image = read(Request(url), LIMIT, 60)
                    if code != 200:
                        raise ValueError("image_download_failed")
                fmt, width, height = inspect_image(image)
                if fmt not in ("png", "jpeg", "webp"):
                    raise ValueError("unexpected_image_format")
                file = basename + "." + fmt
                atomic(out / file, image)
                record_data.update(state="delivered" if abs(width / height - expected_ratio[0] / expected_ratio[1]) < 0.025 else "size_mismatch",
                                   width=width, height=height, format=fmt, file=file, sha256=sha(image))
                break
            if status in (400, 401, 402, 403, 422):
                record_data["state"] = "request_error"
                break
            if route != "generations" and status == 404:
                record_data["state"] = "unconfirmed"
                break
        except (OSError, ValueError, TypeError, KeyError) as exc:
            event["errorClass"] = type(exc).__name__
            if route != "generations":
                record_data["state"] = "lookup_error"
                break
        record_data["state"] = "awaiting_original_result"
        save_json(record, record_data)
    save_json(record, record_data)
    print(json.dumps(record_data, ensure_ascii=False))
    return record_data["state"] == "delivered"


if __name__ == "__main__":
    import fcntl

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verified-new-smoke", action="store_true",
                        help="Use after the original charge and this key's group have been checked")
    args = parser.parse_args()
    private, out = PRIVATE, OUT
    if args.verified_new_smoke:
        private, out = PRIVATE.with_name("flare-1k"), OUT.with_name("flare-1k")
    private.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (private / "run.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        raise SystemExit(0 if run(out, private, allow_create=args.verified_new_smoke) else 1)
