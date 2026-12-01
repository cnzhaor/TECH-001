"""Submit listing-card image requests and recover the original result."""
import base64
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, build_opener

from .collect import atomic, inspect_image, save_json, sha
from .nerv import NoRedirect, client_from, model_from, read_env, safe_id

LIMIT = 32 * 1024 * 1024
opener = build_opener(NoRedirect())


class CatalogUnavailable(ValueError):
    def __init__(self, status, request_id):
        super().__init__("public_catalog_unavailable")
        self.code = status
        self.request_id = safe_id(request_id)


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
    status, headers, raw = read(Request(catalog_url), LIMIT, 30)
    if status != 200:
        raise CatalogUnavailable(status, headers.get("X-Request-Id"))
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


def run(out, private, *, allow_create=False, payload=None, expected_ratio=(3, 4), basename="visual"):
    config = read_env()
    client = client_from(config, "IMAGE")
    base = client.base
    auth = {"Authorization": "Bearer " + config["IMAGE_API_KEY"]}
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
        if payload is None:
            raise ValueError("缺少逐图生成请求。")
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
        save_json(record, record_data)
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
    return record_data["state"] == "delivered"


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


def submit_reference(payload, output, *, basename="visual"):
    root = Path(".local/image-api")
    key = sha(str(output.resolve()).encode())
    private = next((folder / key for folder in root.glob("*-reference") if (folder / key / "request.json").is_file()),
                   root / "workbench" / key)
    private.mkdir(mode=0o700, parents=True, exist_ok=True)
    with request_lock(private / "run.lock"):
        record = output / "result.json"
        previous = json.loads(record.read_bytes()) if record.exists() else None
        if previous and previous["request"] != payload:
            if previous["state"] == "delivered":
                if sha((output / previous["file"]).read_bytes()) != previous["sha256"]:
                    raise ValueError("已归档的底图校验失败")
                return True
            if previous["state"] in {"prepared", "awaiting_original_result", "lookup_error", "unconfirmed"}:
                # An interrupted older request must still be recoverable after a prompt upgrade.
                return run(output, private, allow_create=False, payload=previous["request"],
                           expected_ratio=(3, 4), basename=basename)
            raise ValueError("此目录已有不同参数的请求记录。请返回分镜创建新的生成批次。")
        return run(output, private, allow_create=True, payload=payload, expected_ratio=(3, 4), basename=basename)
