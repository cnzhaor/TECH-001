"""Small Nerv client for the TECH-001 first-image pipeline."""

import argparse
import base64
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NervError(RuntimeError):
    def __init__(self, record):
        self.record = record
        super().__init__(json.dumps(record, ensure_ascii=False))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


DEFAULT_ENV = Path(__file__).resolve().parents[1] / ".env"


def read_env(path=DEFAULT_ENV):
    values = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            match = re.fullmatch(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(.*?)\s*", line)
            if match:
                key, value = match.groups()
                values[key] = value[1:-1] if value[:1] in ('"', "'") and value[:1] == value[-1:] else value
    return values | dict(os.environ)


def safe_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"[\w.:/-]{1,160}", value) else None


def api_base_url(value):
    parts = urlsplit(value)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment):
        raise ValueError("Nerv 地址应为不含账号、查询参数或片段的 HTTPS API 地址")
    return value.rstrip("/")


class Nerv:
    def __init__(self, base_url, key):
        self.base = api_base_url(base_url)
        self._key = key
        self._opener = build_opener(NoRedirect())

    def request(self, path, payload=None, *, timeout=45, body=None, content_type="application/json"):
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode()
        request = Request(self.base + "/" + path.lstrip("/"), data=body, headers={
            "Authorization": "Bearer " + self._key,
            "Content-Type": content_type,
            "Accept": "application/json, text/event-stream, image/*",
            "User-Agent": "TECH-001/1.0",
        })
        start = time.monotonic()
        try:
            with self._opener.open(request, timeout=timeout) as response:
                raw = response.read(48 * 1024 * 1024 + 1)
                record = self._record(path, response.status, response.headers, start)
                mime = response.headers.get_content_type()
                if len(raw) > 48 * 1024 * 1024:
                    raise NervError(record | {"error": "response_too_large"})
                if mime.startswith("image/"):
                    return raw, record
                if mime == "text/event-stream":
                    return read_responses_stream(raw, record), record
                try:
                    result = json.loads(raw)
                except ValueError as exc:
                    raise NervError(record | {"error": "non_json_response"}) from exc
                if not isinstance(result, dict):
                    raise NervError(record | {"error": "unexpected_response"})
                return result, record
        except HTTPError as exc:
            record = self._record(path, exc.code, exc.headers, start)
            try:
                try:
                    error = json.loads(exc.read(32768)).get("error")
                    if isinstance(error, dict):
                        record.update({k: safe_id(error[k]) for k in ("code", "type") if safe_id(error.get(k))})
                        message = error.get("message")
                        if isinstance(message, str):
                            for fragment in (
                                "no available compatible accounts", "no available accounts",
                                "insufficient balance", "async image tasks are not enabled",
                                "not supported", "missing image", "invalid image",
                                "invalid size", "expected size", "image is required",
                                "parse multipart", "not enabled", "model not found",
                            ):
                                if fragment in message.lower():
                                    record["diagnostic"] = fragment
                                    break
                except (ValueError, AttributeError, OSError):
                    pass
            finally:
                exc.close()
            raise NervError(record | {"error": "http_error"}) from None
        except (URLError, TimeoutError, ConnectionError, OSError) as exc:
            cause = getattr(exc, "reason", exc)
            raise NervError({"path": path, "error": "transport_error", "cause": type(cause).__name__}) from None

    @staticmethod
    def _record(path, status, headers, start):
        return {"path": path, "httpStatus": status,
                "requestId": safe_id(headers.get("x-request-id") or headers.get("request-id")),
                "elapsedMs": round((time.monotonic() - start) * 1000)}

    def models(self):
        result, record = self.request("models", timeout=25)
        if not isinstance(result.get("data"), list):
            raise NervError(record | {"error": "models_list_missing"})
        return [model for model in result["data"] if isinstance(model, dict) and safe_id(model.get("id"))], record


def client_from(config, category):
    names = [category + "_BASE_URL", category + "_API_KEY"]
    if missing := [name for name in names if not config.get(name)]:
        raise ValueError("缺少本地配置 " + ", ".join(missing))
    return Nerv(*(config[name] for name in names))


def model_display_key(model):
    normalized = unicodedata.normalize("NFKC", model).casefold().strip()
    dashes = "".join("-" if unicodedata.category(char) == "Pd" else char for char in normalized)
    return re.sub(r"[\s_-]+", "-", dashes)


def model_from(config, category, requested):
    model = requested or config.get(category + "_MODEL")
    if safe_id(model):
        return model
    setting = category + "_MODEL"
    if not isinstance(model, str) or not safe_id(model_display_key(model)):
        raise ValueError(f"请填写有效的 {setting}")
    models, _ = client_from(config, category).models()
    key = model_display_key(model)
    matches = {item["id"] for item in models if model_display_key(item["id"]) == key}
    if len(matches) != 1:
        raise ValueError(f"{setting} 无法唯一匹配 Nerv 模型列表，请填写准确的模型 ID")
    return matches.pop()


def read_responses_stream(raw, record):
    for line in raw.splitlines():
        if not line.startswith(b"data:"):
            continue
        content = line[5:].strip()
        if content == b"[DONE]":
            break
        try:
            event = json.loads(content)
        except ValueError as exc:
            raise NervError(record | {"error": "invalid_sse_event"}) from exc
        event_type = event.get("type")
        if event_type == "response.completed" and isinstance(event.get("response"), dict):
            return event["response"]
        if event_type in ("error", "response.failed", "response.incomplete"):
            raise NervError(record | {"error": event_type, "code": safe_id(event.get("code"))})
    raise NervError(record | {"error": "response_completion_missing"})


def reasoning(client, model, prompt, reference=None, protocol="responses"):
    data_url = None
    if reference:
        data_url = "data:" + reference[0] + ";base64," + base64.b64encode(reference[1]).decode("ascii")
    if protocol == "responses":
        content = [{"type": "input_text", "text": prompt}]
        if data_url:
            content.append({"type": "input_image", "image_url": data_url, "detail": "auto"})
        result, record = client.request("responses", {
            "model": model, "input": [{"role": "user", "content": content}],
            "stream": True, "store": False,
        }, timeout=100)
        parts = [c.get("text", "") for item in result.get("output", [])
                 if item.get("type") == "message" for c in item.get("content", [])
                 if c.get("type") == "output_text"]
    else:
        content = [{"type": "text", "text": prompt}]
        if data_url:
            content.append({"type": "image_url", "image_url": {"url": data_url}})
        result, record = client.request("chat/completions", {
            "model": model, "messages": [{"role": "user", "content": content}],
        }, timeout=100)
        parts = [choice.get("message", {}).get("content", "") for choice in result.get("choices", [])]
    answer = "\n".join(text for text in parts if isinstance(text, str)).strip()
    if not answer:
        raise NervError(record | {"error": "text_output_missing", "model": model})
    return answer, record | {"model": safe_id(result.get("model")) or model,
                             "responseId": safe_id(result.get("id"))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["discover", "text"])
    parser.add_argument("--env", type=Path, default=DEFAULT_ENV)
    parser.add_argument("--model")
    parser.add_argument("--protocol", choices=["responses", "chat/completions"], default="responses")
    args = parser.parse_args()
    config = read_env(args.env)
    if args.action == "text":
        try:
            model = model_from(config, "REASONING", args.model)
            answer, record = reasoning(client_from(config, "REASONING"), model,
                                       "Reply with exactly NERV_OK.", protocol=args.protocol)
            print(json.dumps(record | {"reply": answer, "passed": answer.strip() == "NERV_OK"},
                             ensure_ascii=False))
            return answer.strip() != "NERV_OK"
        except (NervError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
    failures = 0
    for category in ("REASONING", "IMAGE"):
        try:
            models, record = client_from(config, category).models()
            print(json.dumps({"category": category, **record, "models": [
                {k: model[k] for k in ("id", "owned_by", "supported_endpoint_types", "type", "modalities")
                 if k in model} for model in models]}, ensure_ascii=False))
        except (NervError, ValueError) as exc:
            print(json.dumps({"category": category, "diagnostic": str(exc)}, ensure_ascii=False))
            failures += 1
    return bool(failures)


if __name__ == "__main__":
    sys.exit(main())
