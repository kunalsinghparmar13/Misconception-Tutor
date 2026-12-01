"""Wake-and-proxy Lambda for the Misconception Tutor model server on EC2.

The tutor's LLM_BACKEND_URL points at this function's URL (fixed HTTPS address). For every request it:
  * checks the bearer token (the same value llama-server uses, kept in SSM Parameter Store),
  * GET  /health   -> 200 when the model answers; otherwise 503 {"status": "sleeping" | "starting"}.
                     Never starts the instance, so status polling can't keep the GPU running.
  * POST /wake     -> starts the stopped instance (202 {"status": "starting"}), or keeps a running one
                     awake for another idle period (200 {"status": "ready"}).
  * /v1/...        -> forwarded to the instance. If the instance is stopped it is started and the call
                     gets 503 {"status": "starting", "error": "model_starting"} so the tutor can wait.

Environment: INSTANCE_ID, TOKEN_PARAM.
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import ssl
import urllib.error
import urllib.request

import boto3

INSTANCE_ID = os.environ["INSTANCE_ID"]
TOKEN_PARAM = os.environ["TOKEN_PARAM"]

ec2 = boto3.client("ec2")
ssm = boto3.client("ssm")
_token: str | None = None

# The instance presents a self-signed certificate: traffic is encrypted, the token is the access control.
_TLS = ssl.create_default_context()
_TLS.check_hostname = False
_TLS.verify_mode = ssl.CERT_NONE


def _expected_token() -> str:
    global _token
    if _token is None:
        _token = ssm.get_parameter(Name=TOKEN_PARAM, WithDecryption=True)["Parameter"]["Value"]
    return _token


def _reply(status: int, body, content_type: str = "application/json") -> dict:
    return {
        "statusCode": status,
        "headers": {"Content-Type": content_type, "Cache-Control": "no-store"},
        "body": body if isinstance(body, str) else json.dumps(body),
    }


def _instance() -> dict:
    res = ec2.describe_instances(InstanceIds=[INSTANCE_ID])
    return res["Reservations"][0]["Instances"][0]


def _start() -> None:
    try:
        ec2.start_instances(InstanceIds=[INSTANCE_ID])
    except ec2.exceptions.ClientError as exc:  # e.g. still stopping; the next call starts it
        print("start_instances failed:", exc)


def _starting(message: str = "The model is waking up. This takes about 2-3 minutes.") -> dict:
    return _reply(503, {"status": "starting", "error": "model_starting", "message": message})


def _forward(ip: str, method: str, path: str, query: str, headers: dict, body: bytes | None, timeout: float) -> dict:
    url = f"https://{ip}{path}" + (f"?{query}" if query else "")
    fwd = {"Content-Type": headers.get("content-type", "application/json")}
    if "authorization" in headers:
        fwd["Authorization"] = headers["authorization"]
    req = urllib.request.Request(url, data=body, method=method, headers=fwd)
    try:
        with urllib.request.urlopen(req, context=_TLS, timeout=timeout) as res:
            return _reply(res.status, res.read().decode("utf-8", "replace"), res.headers.get("Content-Type", "application/json"))
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        if exc.code == 503:  # llama-server is still loading the model
            return _starting("The model is loading. Almost ready.")
        return _reply(exc.code, text, exc.headers.get("Content-Type", "application/json"))
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
        print("forward failed:", type(exc).__name__, exc)
        return _starting()


def handler(event, context):
    http = (event.get("requestContext") or {}).get("http") or {}
    method = http.get("method", "GET").upper()
    path = event.get("rawPath") or "/"
    query = event.get("rawQueryString") or ""
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}

    given = headers.get("authorization", "")
    if not hmac.compare_digest(given.encode(), f"Bearer {_expected_token()}".encode()):
        return _reply(401, {"error": "unauthorized"})

    inst = _instance()
    state = inst["State"]["Name"]
    ip = inst.get("PublicIpAddress")
    remaining = max(5.0, context.get_remaining_time_in_millis() / 1000 - 5)

    if path == "/wake":
        if state == "running" and ip:
            res = _forward(ip, "GET", "/keepalive", "", headers, None, 10)
            return _reply(200, {"status": "ready"}) if res["statusCode"] < 300 else _reply(202, {"status": "starting"})
        if state == "stopped":
            _start()
        return _reply(202, {"status": "starting"})

    if path in ("/health", "/api/health", "/api/ready"):
        if state != "running" or not ip:
            status = "starting" if state == "pending" else "sleeping"
            return _reply(503, {"status": status, "error": f"model_{status}"})
        res = _forward(ip, "GET", "/health", "", headers, None, 8)
        if res["statusCode"] == 200:
            return _reply(200, {"status": "ready", "model": "misconception-tutor-gemma4-e4b", "model_loaded": True})
        return _reply(503, {"status": "starting", "error": "model_starting"})

    if not path.startswith("/v1/"):
        return _reply(404, {"error": "not found"})

    if state != "running" or not ip:
        if state == "stopped":
            _start()
        return _starting()

    body = event.get("body")
    if body is not None:
        body = base64.b64decode(body) if event.get("isBase64Encoded") else body.encode("utf-8")
    return _forward(ip, method, path, query, headers, body, remaining)
