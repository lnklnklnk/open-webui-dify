"""
title: Dify Workflows
description: Build and test Dify workflow drafts and Agent v2 configurations with a personal Console session.
version: 2.3.1
license: MIT
required_open_webui_version: 0.14.0
requirements: httpx
"""

# MIT License
#
# Copyright (c) 2026 Alexander Eroshkin
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

import asyncio
import base64
import copy
import hashlib
import heapq
import json
import os
import re
import ssl
import time
import weakref
from http.cookies import SimpleCookie
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

# Set these in the server environment or render a site-specific copy with configure.py.
# Personal settings must never control where a password or session is sent.
_SITE = {}
_URL = _SITE.get("url") or os.getenv("DIFY_CONSOLE_URL", "")
_WORKSPACE = _SITE.get("workspace") or os.getenv("DIFY_WORKSPACE_ID", "")
_CA = _SITE.get("ca") or os.getenv("DIFY_CONSOLE_CA_PEM", "")
_CONNECT = "Open Dify Workflows user settings and sign in to Dify again. Never send credentials in chat."
_RELOAD = "The draft changed. Read the current version and reconcile the edits before saving."
_UNKNOWN = "The request may have completed. Check the draft or run history before retrying."
_REDACTED = "[redacted]"
_MAX_AGENT_REPLY = 65_536
_COOKIE_KEYS = ("access_token", "refresh_token", "csrf_token")
_FAILED_NODE_FIELDS = ("node_id", "title", "node_type", "error")
_SENSITIVE = re.compile(
    r"(^|[_-])(password|passwd|secret|token|api[_-]?key|authorization|access[_-]?token|refresh[_-]?token|csrf[_-]?token|cookie|webhook_url|webhook_debug_url)$",
    re.I,
)
_CREDENTIAL = re.compile(
    r"dpat_[A-Za-z0-9._-]+|Bearer\s+[A-Za-z0-9._~+/-]+=*|https?://[^\s\"']+/triggers/webhook(?:-debug)?/[^\s\"']+",
    re.I,
)
_LOCKS = weakref.WeakValueDictionary()


class Problem(Exception):
    """Only raise this with text safe to show to the model."""


class Rejected(Problem):
    def __init__(self, status, code=""):
        self.status = status
        self.code = code
        safe = {
            400: "Dify rejected the input. Check the fields and node configuration.",
            401: _CONNECT,
            403: "Dify denied this action. Check the workspace, account role and session.",
            404: "The requested resource is missing or inaccessible.",
            409: "Dify reported a conflict. Check the name and current draft.",
            422: "Dify could not validate the supplied fields.",
            429: "Dify rate limit reached. Wait before trying again.",
        }
        message = safe.get(status, "Unexpected Dify response. " + _UNKNOWN)
        if code == "agent_preview_unavailable":
            message = (
                "Agent Preview is unavailable. Test the Agent node through run_workflow. No preview ran."
            )
        if code in ("draft_workflow_not_sync", "workflow_not_sync", "draft_changed"):
            message = _RELOAD
        super().__init__(f"HTTP {status}. {message}")


def _uuid(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, TypeError):
        raise Problem("Use a valid UUID returned by Dify.") from None


def _node_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value):
        raise Problem("Use a node ID made of letters, digits, underscores or hyphens.")
    return value


def _pick(data, *fields):
    return {k: data[k] for k in fields if k in data and data[k] is not None}


def _short(value, size=4000, *, secrets):
    """Redact while field names and complete credentials are still available."""
    value = _safe(value, secrets)
    raw = json.dumps(value, ensure_ascii=False)
    if len(raw) <= size:
        return value
    return {"preview": raw[:size], "truncated": True, "characters": len(raw)}


def _secret_spans(text, secret):
    start = text.find(secret)
    while start >= 0:
        yield start, start + len(secret)
        start = text.find(secret, start + 1)


def _safe_text(text, secrets):
    # Match the original text. Replacing a session value first can leave part
    # of a longer Bearer credential or a rotated token visible.
    matches = [_secret_spans(text, s) for s in secrets if s and s in text]
    if not matches:
        return _CREDENTIAL.sub(_REDACTED, text)
    matches.append(m.span() for m in _CREDENTIAL.finditer(text))
    parts = []
    end = 0
    for start, stop in heapq.merge(*matches):
        if start >= end:
            parts.extend((text[end:start], _REDACTED))
        end = max(end, stop)
    return "".join(parts) + text[end:]


def _safe(value, secrets=()):
    if isinstance(value, dict):
        return {
            _safe_text(k, secrets): _REDACTED if _SENSITIVE.search(k) and v else _safe(v, secrets)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_safe(v, secrets) for v in value]
    if isinstance(value, str):
        return _safe_text(value, secrets)
    return value


def _text(value, label, limit, required=True):
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        raise Problem(f"Check {label}. Maximum length is {limit} characters.")
    if _CREDENTIAL.search(value) or _REDACTED in value:
        raise Problem(f"Remove credentials or masked values from {label}.")
    return value.strip()


def _site():
    url = _URL.strip().rstrip("/")
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.path
        or parts.query
        or parts.fragment
        or "\\" in url
        or any(c.isspace() for c in url)
    ):
        raise Problem("The administrator must configure an HTTPS Dify origin without a path.")
    ctx = ssl.create_default_context()
    if _CA:
        ctx.load_verify_locations(cadata=_CA.strip().replace("\\n", "\n"))
    return url, _uuid(_WORKSPACE), ctx


def _options(ctx):
    return {
        "verify": ctx,
        "follow_redirects": False,
        "trust_env": False,
        "timeout": httpx.Timeout(12, connect=5),
    }


def _clock():
    return int(time.time())


def _tokens(response, url, workspace):
    """Dify rotates all three cookies. Read the actual server lifetimes."""
    cookies = SimpleCookie()
    for header in response.headers.get_list("set-cookie"):
        cookies.load(header)
    prefix = "__Host-" if "__Host-access_token" in cookies else ""
    now = _clock()
    result = {"url": url, "workspace": workspace, "prefix": prefix}
    for key in _COOKIE_KEYS:
        item = cookies.get(prefix + key)
        if not item or not re.fullmatch(r"[a-zA-Z0-9._=-]{12,8192}", item.value):
            raise Problem(_CONNECT)
        result[key] = item.value
        result[key + "_until"] = now + int(item["max-age"] or 0)
    if min(result[k + "_until"] for k in _COOKIE_KEYS) <= now:
        raise Problem("The console returned missing or expired session cookies.")
    return result


def _headers(session, refresh=False):
    keys = ("refresh_token", "csrf_token") if refresh else ("access_token", "csrf_token")
    return {
        "Cookie": "; ".join(session["prefix"] + k + "=" + session[k] for k in keys),
        "X-CSRF-Token": session["csrf_token"],
        "Accept": "application/json, text/event-stream",
    }


def _crypto():
    from open_webui.env import ENABLE_VALVE_ENCRYPTION
    from open_webui.utils.valves import encrypt_valves, decrypt_valves

    if not ENABLE_VALVE_ENCRYPTION:
        raise Problem("Ask the administrator to enable Open WebUI valve encryption before connecting.")
    return encrypt_valves, decrypt_valves


def _seal(session):
    # WebUI returns decrypted user settings to the browser. Keep this value opaque there too.
    blob = _crypto()[0](session)
    if not isinstance(blob, str):
        raise Problem("Session encryption failed.")
    return blob


def _open(blob, url, workspace):
    if not isinstance(blob, str) or not blob:
        raise Problem(_CONNECT)
    data = _crypto()[1](blob)
    if not data or data.get("url") != url or data.get("workspace") != workspace:
        raise Problem(_CONNECT)
    return data


def _login(email, password):
    """Exchange credentials while validating the settings form, before WebUI saves it."""
    _crypto()
    url, workspace, ctx = _site()
    if len(email) > 320 or len(password) > 4096:
        raise Problem("Check the email and password.")
    with httpx.Client(**_options(ctx)) as client:
        response = client.post(
            url + "/console/api/login",
            json={
                "email": email.strip(),
                "password": base64.b64encode(password.encode()).decode(),
                "remember_me": False,
            },
        )
        if response.status_code != 200 or response.json().get("result") != "success":
            raise Problem("Dify login failed. Check the account, password and login method.")
        session = _tokens(response, url, workspace)
        client.cookies.clear()
        check = client.get(url + "/console/api/workspaces/current/summary", headers=_headers(session))
        if check.status_code != 200 or check.json().get("id") != workspace:
            raise Problem("Select the configured workspace in Dify and sign in again.")
        return _seal(session)


class PersonalSettings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, extra="ignore")
    EMAIL: str = Field("", exclude=True, description="Dify email. Enter only when connecting.")
    PASSWORD: str = Field(
        "",
        exclude=True,
        repr=False,
        json_schema_extra={"input": {"type": "password"}},
        description="Dify password for one sign-in. Never enter it in chat.",
    )
    DISCONNECT: bool = Field(False, exclude=True, description="Forget this connection on save.")
    SESSION: SkipJsonSchema[str] = Field("", repr=False)

    @model_validator(mode="after")
    def exchange(self):
        if self.DISCONNECT:
            self.SESSION = ""
        elif self.EMAIL or self.PASSWORD:
            try:
                if not self.EMAIL.strip() or not self.PASSWORD:
                    raise Problem("Enter both Dify email and password.")
                self.SESSION = _login(self.EMAIL, self.PASSWORD)
            except Problem as exc:
                raise ValueError(str(exc)) from None
            except Exception:
                raise ValueError(
                    "Dify login failed. Check the server address, certificate and account."
                ) from None
            finally:
                self.EMAIL = self.PASSWORD = ""
        return self


def _store():
    from open_webui.models.tools import Tools as WebUITools

    return WebUITools


class Sessions:
    """Read fresh user settings on each call, including calls within the same chat turn."""

    def __init__(self, user, tool_id):
        self.uid = (user or {}).get("id")
        if not self.uid or not tool_id:
            raise Problem("Use the tool from a signed-in Open WebUI account.")
        self.tool = tool_id
        self.url, self.workspace, self.ctx = _site()
        self.secrets = set()

    async def read(self):
        settings = await _store().get_user_valves_by_id_and_user_id(self.tool, self.uid)
        blob = (settings or {}).get("SESSION")
        data = _open(blob, self.url, self.workspace)
        self.secrets.update(data[k] for k in _COOKIE_KEYS)
        return settings, data

    async def active(self, http, rejected=None):
        key = (self.tool, self.uid)
        lock = _LOCKS.setdefault(key, asyncio.Lock())
        async with lock:
            settings, session = await self.read()
            remaining = min(session["access_token_until"], session["csrf_token_until"]) - _clock()
            if remaining > 300 and session["access_token"] != rejected:
                return session
            if session["refresh_token_until"] <= _clock():
                raise Problem(_CONNECT)
            response = await http.post(
                self.url + "/console/api/refresh-token", headers=_headers(session, True)
            )
            if response.status_code != 200:
                raise Rejected(response.status_code)
            updated = _tokens(response, self.url, self.workspace)
            self.secrets.update(updated[k] for k in _COOKIE_KEYS)
            blob = _seal(updated)
            current = await _store().get_user_valves_by_id_and_user_id(self.tool, self.uid)
            if not current or current.get("SESSION") != settings["SESSION"]:
                raise Problem("Connection changed while refreshing. Retry from the current session.")
            saved = await _store().update_user_valves_by_id_and_user_id(
                self.tool, self.uid, {**current, "SESSION": blob}
            )
            if not saved or saved.get("SESSION") != blob:
                raise Problem("Could not save the rotated session. " + _CONNECT)
            return updated


async def _events(response, agent=False, *, secrets):
    """Keep only the visible response, run ID and compact diagnostics."""
    result = {}
    answer = ""
    async for line in response.aiter_lines():
        if not line.startswith("data:"):
            continue
        chunk = line[5:].strip()
        if not chunk or chunk == "[DONE]":
            continue
        event = json.loads(chunk)
        data = event.get("data") or {}
        kind = event.get("event")
        if kind == "error":
            error = _safe(event.get("message") or data.get("error") or "Dify reported an error.", secrets)
            if not isinstance(error, str):
                error = json.dumps(error, ensure_ascii=False)
            return {**result, "status": "failed", "error": error[:500]}
        if agent:
            result.update(_pick(event, "conversation_id", "message_id"))
            if kind == "message_replace":
                answer = ""
            if kind in ("message", "agent_message", "message_replace"):
                # Credentials can span events. Never display a partially buffered reply.
                part = event.get("answer") or ""
                if answer is not None:
                    if len(answer) + len(part) > _MAX_AGENT_REPLY:
                        answer = None
                    else:
                        answer += part
            if kind == "message_end":
                if answer is None:
                    answer = "[answer omitted because it was too large to redact safely]"
                return {**result, "answer": _safe_text(answer, secrets)[:6500], "status": "succeeded"}
            continue
        if event.get("workflow_run_id"):
            result["run_id"] = event["workflow_run_id"]
        if kind == "workflow_started" and data.get("id"):
            result.setdefault("run_id", data["id"])
        if kind == "node_finished" and data.get("error"):
            result["failed_node"] = _pick(data, *_FAILED_NODE_FIELDS)
        if kind in ("workflow_finished", "workflow_paused"):
            result.update(_pick(data, "status", "error", "elapsed_time", "total_steps", "total_tokens"))
            if kind == "workflow_paused":
                result["status"] = "paused"
            result["outputs"] = _short(data.get("outputs"), secrets=secrets)
            return result
    return {**result, "status": "unknown", "error": "Stream ended early. Check history before retrying."}


def _api_sources(endpoints):
    """Only operator-pinned GET routes may be turned into tools."""
    sources = {}
    if not isinstance(endpoints, (tuple, list)):
        raise ValueError("Expected a list of allowed GET endpoints.")
    for endpoint in endpoints:
        parts = urlsplit(endpoint)
        if (
            parts.scheme not in ("https", "http")
            or not parts.hostname
            or parts.username is not None
            or not re.fullmatch(r"[a-zA-Z0-9._:-]+", parts.netloc)
            or not re.fullmatch(r"(?:/(?:[A-Za-z0-9_-][.A-Za-z0-9_-]*|\{[A-Za-z0-9_]+\}))+", parts.path)
            or endpoint != f"{parts.scheme}://{parts.netloc}{parts.path}"
        ):
            raise ValueError("Expected an absolute HTTP(S) GET endpoint template without credentials or queries.")
        origin = f"{parts.scheme}://{parts.netloc}"
        sources.setdefault(origin, set()).add(parts.path)
    return sources


def _api_origin(url):
    url = _text(url, "documentation URL", 2048).split("#", 1)[0].rstrip("/")
    for origin in _api_sources(_SITE.get("api_endpoints", [])):
        if url in (origin, origin + "/docs", origin + "/openapi.json"):
            return origin
    raise Problem("Use an administrator-approved API documentation URL.")


def _operation(doc, path):
    route = doc["paths"].get(path) or {}
    op = route.get("get")
    if not isinstance(op, dict) or op.get("security", doc.get("security")) or op.get("requestBody"):
        return None
    name = op.get("operationId", "")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,127}", name):
        return None
    params = {}
    for p in (route.get("parameters") or []) + (op.get("parameters") or []):
        kind, field = p.get("in"), p.get("name", "")
        if kind not in ("path", "query") or not re.fullmatch(r"[A-Za-z_][\w-]{0,63}", field):
            return None
        prop = p.get("schema", {})
        if prop.get("type") not in ("string", "integer", "number", "boolean") or _SENSITIVE.search(field):
            return None
        if any(isinstance(v, (list, dict)) for k, v in prop.items() if k != "enum"):
            return None
        if "enum" in prop and (not isinstance(prop["enum"], list) or
                               any(isinstance(v, (dict, list)) for v in prop["enum"])):
            return None
        params[field] = {
            "in": kind,
            "name": field,
            "required": kind == "path" or bool(p.get("required")),
            "schema": _pick(prop, "type", "format", "enum", "minimum", "maximum", "maxLength", "minLength"),
        }
        if p.get("description"):
            params[field]["description"] = _text(p["description"], "parameter description", 512)
    if {s for s in params if params[s]["in"] == "path"} != set(re.findall(r"\{(\w+)\}", path)):
        return None
    response = op.get("responses", {}).get("200", {}).get("content", {}).get("application/json", {})
    schema = response.get("schema") or {}
    ref = re.fullmatch(r"#/components/schemas/([a-zA-Z0-9._-]+)", schema.get("$ref", ""))
    if ref:
        schema = doc.get("components", {}).get("schemas", {}).get(ref[1], {})
    fields = {}
    for key, prop in (schema.get("properties") or {}).items():
        if (
            re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_-]{0,63}", key) and not _SENSITIVE.search(key)
            and prop.get("type") in ("boolean", "string", "number", "integer")
        ):
            fields[key] = {"type": prop["type"]}
    success = {"description": "Successful response"}
    if fields:
        success["content"] = {"application/json": {"schema": {"type": "object", "properties": fields}}}
    summary = _text(op.get("summary") or name, "operation summary", 180)
    return {
        "operationId": name,
        "summary": summary,
        "description": _text(op.get("description") or summary, "operation description", 2048),
        "parameters": list(params.values()),
        "responses": {"200": success},
    }


async def _api_document(url):
    origin = _api_origin(url)
    # Never use the Dify client or its session cookies for a documentation request.
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=8) as client:
        try:
            async with client.stream("GET", origin + "/openapi.json", headers={"Accept": "application/json"}) as r:
                if r.status_code != 200:
                    raise Problem(f"OpenAPI document returned HTTP {r.status_code}. Redirects are disabled.")
                buf = bytearray()
                async for chunk in r.aiter_bytes(65536):
                    buf.extend(chunk)
                    if len(buf) > 1_000_000:
                        raise Problem("OpenAPI document exceeds 1 MB.")
            doc = json.loads(buf)
            if not str(doc.get("openapi", "")).startswith("3.") or not isinstance(doc.get("paths"), dict):
                raise Problem("Expected an OpenAPI 3 JSON document.")
            operations = {}
            for path in sorted(_api_sources(_SITE["api_endpoints"])[origin]):
                op = _operation(doc, path)
                if op:
                    key = op["operationId"]
                    if key in operations:
                        raise Problem("Duplicate operation IDs in the API document.")
                    operations[key] = (path, op)
        except httpx.HTTPError:
            raise Problem("Cannot read the approved OpenAPI document from Open WebUI.") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Problem("Invalid OpenAPI document or unsupported parameters.") from None
    return origin, operations


def _tool_entry(provider, tool):
    return {
        "provider_id": _uuid(provider["id"]),
        "provider": provider["name"],
        "tool_name": tool["name"],
        "ref": _uuid(provider["id"]) + ":" + tool["name"],
    }


def _api_bindings(soul):
    return [
        _pick(t, "provider_id", "provider", "tool_name", "enabled")
        for t in ((soul.get("tools") or {}).get("dify_tools") or [])
        if t.get("provider_type") == "api"
    ]


def _tool_keys(soul):
    return sorted(
        (str(t.get("provider_id")), str(t.get("tool_name")), bool(t.get("enabled")))
        for t in _api_bindings(soul)
    )


def _trace_node(step, *, secrets=()):
    """Report observed field names and tool activity, without raw request or model data."""
    row = _pick(step, "node_id", "node_type", "title", "status", "error", "elapsed_time")
    outputs = step.get("outputs")
    if row.get("node_type") == "trigger-webhook" and isinstance(outputs, dict):
        fields = []
        for name, value in outputs.items():
            if name == "_webhook_raw" and isinstance(value, dict):
                if "body" in value:
                    fields.append(name + ".body")
            elif re.fullmatch(r"[a-zA-Z_][\w-]{0,63}", name) and not _SENSITIVE.search(name):
                fields.append(name)
        row["output_fields"] = fields[:24]
    meta = step.get("execution_metadata")
    if row.get("node_type") == "agent" and isinstance(meta, dict):
        logs = meta.get("agent_log")
        if isinstance(logs, dict):
            # Stored Agent v2 runs wrap the executed calls alongside the roster.
            # The roster alone is not evidence that a tool ran.
            logs = logs.get("action_logs")
        if isinstance(logs, list):
            calls = []
            for entry in logs:
                data = entry.get("data") if isinstance(entry, dict) else None
                name = data.get("tool_name") if isinstance(data, dict) else None
                if not isinstance(name, str) or not name:
                    continue
                if len(calls) == 20:
                    row["tool_activity_truncated"] = True
                    break
                status = entry.get("status") or "unknown"
                calls.append({
                    "name": _safe_text(name, secrets)[:128],
                    "status": _safe_text(status, secrets)[:32] if isinstance(status, str) else "unknown",
                })
            row["tool_activity"] = calls
    return row


class Console:
    """One HTTP client per invocation. Routes are fixed by the tool."""

    def __init__(self, http, sessions):
        self.http = http
        self.sessions = sessions
        self.session = None

    async def connect(self):
        self.session = await self.sessions.active(self.http)
        data = await self.request("GET", "workspaces/current/summary")
        if data.get("id") != self.sessions.workspace:
            raise Problem("Select the configured workspace in Dify and reconnect.")

    async def request(self, method, path, *, query=None, body=None, agent=False):
        url = self.sessions.url + "/console/api/" + path
        for attempt in range(2):
            token = self.session["access_token"]
            async with self.http.stream(
                method,
                url,
                params=query,
                json=body,
                headers=_headers(self.session),
                timeout=125 if path.endswith(("/run", "/chat-messages")) else 20,
            ) as response:
                if response.status_code == 401 and attempt == 0 and method == "GET":
                    self.session = await self.sessions.active(self.http, rejected=token)
                    if path != "workspaces/current/summary":
                        summary = await self.request("GET", "workspaces/current/summary")
                        if summary.get("id") != self.sessions.workspace:
                            raise Problem("The active Dify workspace changed.")
                    continue
                if not 200 <= response.status_code < 300:
                    await response.aread()
                    try:
                        code = response.json().get("code", "")
                    except (ValueError, AttributeError):
                        code = ""
                    raise Rejected(response.status_code, code)
                if response.headers.get("content-type", "").startswith("text/event-stream"):
                    return await _events(response, agent, secrets=self.sessions.secrets)
                await response.aread()
                return response.json()

    async def read_api_docs(self, url):
        origin, operations = await _api_document(url)
        return {
            "origin": origin,
            "operations": [
                {"method": "GET", "path": path, "operation_id": key,
                 "summary": op["summary"], "description": op["description"], "parameters": op["parameters"],
                 "response_fields": list(op["responses"]["200"].get("content", {}).get(
                     "application/json", {}).get("schema", {}).get("properties", {}))}
                for key, (path, op) in operations.items()
            ],
        }

    async def _catalog(self):
        providers = await self.request("GET", "workspaces/current/tools/api")
        return [p for p in providers if p.get("type") == "api"]

    async def list_api_tools(self):
        return {"tools": [_tool_entry(p, t) for p in await self._catalog() for t in p["tools"]]}

    async def create_api_tool(self, url, operation_id, provider_name, tool_name):
        provider = _text(provider_name, "provider name", 64)
        origin, operations = await _api_document(url)
        if operation_id not in operations:
            raise Problem("Select an exact operation_id from read_api_docs.")
        path, op = operations[operation_id]
        tool_name = _text(tool_name or operation_id, "tool name", 64)
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,63}", tool_name):
            raise Problem("Choose a short tool_name with letters, digits and underscores.")
        if any(p["name"].casefold() == provider.casefold() for p in await self._catalog()):
            raise Problem("This provider already exists. Read list_api_tools or choose a new provider name.")
        # Build one operation from scratch. Never forward servers, refs or authentication from the document.
        schema = json.dumps({
            "openapi": "3.0.3",
            "info": {"title": provider, "version": "1.0.0", "description": op["summary"]},
            "servers": [{"url": origin}],
            "paths": {path: {"get": {**op, "operationId": tool_name}}},
        }, ensure_ascii=False)
        root = "workspaces/current/tool-provider/api/"
        parsed = await self.request("POST", root + "schema", body={"schema": schema})
        methods = parsed.get("parameters_schema") or []
        if (
            parsed.get("schema_type") != "openapi" or len(methods) != 1
            or methods[0].get("operation_id") != tool_name or methods[0].get("method", "").lower() != "get"
        ):
            raise Problem("Dify did not recognize the selected GET operation.")
        payload = {
            "schema": schema, "schema_type": "openapi", "provider": provider,
            "icon": {"background": "#EAF2FC", "content": "\U0001F4C1"},
            "credentials": {"auth_type": "none"},
        }
        await self.request("POST", root + "add", body=payload)
        matches = [p for p in await self._catalog() if p["name"] == provider]
        if len(matches) != 1 or [t["name"] for t in matches[0]["tools"]] != [tool_name]:
            raise Problem("Could not verify the new provider. Check list_api_tools before retrying.")
        return {"created": True, **_tool_entry(matches[0], matches[0]["tools"][0])}

    async def add_agent_tools(self, agent_id, draft_hash, tools):
        if not isinstance(tools, list) or not 1 <= len(tools) <= 20 or not all(isinstance(t, str) for t in tools):
            raise Problem("Pass a list of tool refs from list_api_tools or create_api_tool.")
        current = await self._state(agent_id)
        if _agent_hash(current) != draft_hash:
            raise Problem(_RELOAD)
        catalog = (await self.list_api_tools())["tools"]
        body = _payload(current, "", "", "")
        soul = body["agent_soul"]
        if not soul.get("tools"):
            soul["tools"] = {}
        attached = soul["tools"].setdefault("dify_tools", [])
        changed = False
        for ref in dict.fromkeys(tools):
            matches = [t for t in catalog if ref in (t["ref"], t["tool_name"])]
            if len(matches) != 1:
                raise Problem("Unknown or ambiguous API tool. Use its exact ref from list_api_tools.")
            item = matches[0]
            key = item["provider_id"], item["tool_name"]
            if (*key, True) in _tool_keys(soul):
                continue
            if any((t.get("name") or t.get("tool_name")) == key[1] for t in attached):
                raise Problem("A tool with this name is already configured. Keep unique tool names.")
            config = await self.request(
                "GET", "workspaces/current/tool-provider/api/get", query={"provider": item["provider"]}
            )
            if config.get("credentials", {}).get("auth_type") != "none":
                raise Problem("Only API tools without stored credentials can be attached.")
            attached.append({
                **_pick(item, "provider_id", "provider", "tool_name"),
                "provider_type": "api", "credential_type": "unauthorized",
                "enabled": True, "runtime_parameters": {},
            })
            changed = True
        if not changed:
            return {"saved": True, **_info(current)}
        return await self._save_agent(agent_id, draft_hash, body)

    async def list_models(self, query, page):
        data = await self.request("GET", "workspaces/current/models/model-types/llm")
        rows = []
        needle = _text(query, "query", 255, False).casefold()
        for provider in data["data"]:
            for item in provider.get("models", []):
                if item.get("status", "active") != "active":
                    continue
                name = item["model"]
                if needle not in (provider["provider"] + " " + name).casefold():
                    continue
                rows.append(
                    {
                        "provider": provider["provider"],
                        "name": name,
                        "mode": (item.get("model_properties") or {}).get("mode", "chat"),
                    }
                )
        start = (_page(page) - 1) * 20
        return {"models": rows[start : start + 20], "has_more": len(rows) > start + 20}

    async def list_workflows(self, name, page):
        query = {"mode": "workflow", "page": _page(page), "limit": 20}
        if name:
            query["name"] = _text(name, "name", 255)
        data = await self.request("GET", "apps", query=query)
        return {
            "workflows": [
                _pick(app, "id", "name", "updated_at")
                for app in data["data"]
                if app.get("mode") == "workflow"
            ],
            "has_more": bool(data.get("has_more")),
        }

    async def create_workflow(self, name):
        data = await self.request("POST", "apps", body={"mode": "workflow", "name": _text(name, "name", 255)})
        return {
            "created": True,
            "app_id": _uuid(data["id"]),
            "next": "Use get_workflow to read the current draft hash.",
        }

    async def check_app(self, app_id):
        data = await self.request("GET", "apps/" + _uuid(app_id))
        if data.get("id") != app_id or data.get("mode") != "workflow":
            raise Problem("Select a workflow application using list_workflows.")

    async def draft(self, app_id):
        try:
            draft = await self.request("GET", f"apps/{_uuid(app_id)}/workflows/draft")
        except Rejected as exc:
            if exc.status == 404 and exc.code == "draft_workflow_not_exist":
                return {
                    "hash": None,
                    "graph": {"nodes": [], "edges": []},
                    "features": {},
                    "conversation_variables": [],
                }
            raise
        if not draft.get("hash"):
            raise Problem("Missing draft version. Editing is disabled for this response.")
        return draft

    async def get_workflow(self, app_id, offset):
        draft = await self.draft(app_id)
        graph = _safe(draft["graph"], self.sessions.secrets)
        raw = json.dumps(graph, ensure_ascii=False, separators=(",", ":"))
        if type(offset) is not int or not 0 <= offset < len(raw):
            raise Problem("Invalid offset. Use the previous next_offset value.")
        result = {"app_id": app_id, "draft_hash": draft["hash"] or "new"}
        if not offset and len(raw) <= 9000:
            return {**result, "graph": graph}
        end = offset + 9000
        return {**result, "graph_json": raw[offset:end], "next_offset": end if end < len(raw) else None}

    async def validate_workflow(self, app_id, graph):
        issues = _issues(graph)
        return {
            "valid": not issues,
            "issues": issues[:20],
            "issue_count": len(issues),
            "scope": "local graph structure",
        }

    async def _save(self, app_id, draft, graph):
        body = {
            "graph": graph,
            "features": draft["features"],
            "hash": draft["hash"],
            "conversation_variables": draft.get("conversation_variables", []),
        }
        data = await self.request("POST", f"apps/{_uuid(app_id)}/workflows/draft", body=body)
        actual = await self.draft(app_id)
        if not data.get("hash") or data["hash"] != actual["hash"]:
            raise Problem("The saved version could not be verified. Read the draft before retrying.")
        return actual

    async def _webhook(self, app_id, node_id):
        info = await self.request(
            "GET", f"apps/{_uuid(app_id)}/workflows/triggers/webhook", query={"node_id": _node_id(node_id)}
        )
        if info.get("node_id") != node_id or not info.get("webhook_url"):
            raise Problem("No webhook is registered for this node.")
        return info

    async def update_workflow(self, app_id, graph, draft_hash):
        draft = await self.draft(app_id)
        if (draft["hash"] or "new") != draft_hash:
            raise Problem(_RELOAD)
        issues = _issues(graph)
        if issues:
            return {"saved": False, "issues": issues[:20], "issue_count": len(issues)}
        graph = copy.deepcopy(graph)
        _restore_graph(graph, draft["graph"], self.sessions.secrets)
        _complete_graph(graph)
        # Dify can project a previous inline job over the pending graph on GET.
        # Keep the caller's tasks independent of all intermediate readbacks.
        tasks = {n["id"]: n["data"]["agent_task"] for n in graph["nodes"] if _v2(n["data"])}
        copies = {}
        for node in graph["nodes"]:
            data = node["data"]
            if data.get("copy_from_agent_id"):
                source = await self._state(data.pop("copy_from_agent_id"))
                copies[node["id"]] = _copy_soul(source)
                data["agent_binding"] = {"binding_type": "inline_agent"}
            if data["type"] == "trigger-webhook":
                data.setdefault("webhook_url", "")
                data.pop("webhook_debug_url", None)
        current = await self._save(app_id, draft, graph)
        try:
            for node_id, soul in copies.items():
                current = await self._inline(app_id, current, node_id, soul, tasks[node_id])
            graph = copy.deepcopy(current["graph"])
            needs_url = False
            for node in graph["nodes"]:
                data = node["data"]
                if data["type"] == "trigger-webhook":
                    info = await self._webhook(app_id, node["id"])
                    if data.get("webhook_url") != info["webhook_url"]:
                        data["webhook_url"] = info["webhook_url"]
                        needs_url = True
            if needs_url:
                current = await self._save(app_id, current, graph)
            for node_id, task in tasks.items():
                if _find(current["graph"], node_id)["data"].get("agent_task") != task:
                    return {
                        "saved": True,
                        "complete": False,
                        "app_id": app_id,
                        "warning": f"Agent task mismatch on {node_id}. Read get_workflow before running.",
                    }
        except (Problem, httpx.HTTPError, KeyError, ValueError, TypeError):
            return {
                "saved": True,
                "complete": False,
                "app_id": app_id,
                "warning": "Draft saved. Agent or webhook setup is incomplete. Read get_workflow before retrying.",
            }
        return {"saved": True, "complete": True, "app_id": app_id, "draft_hash": current["hash"]}

    async def _inline(self, app_id, draft, node_id, soul, task):
        # Match the editor's node_job_only operation. This never publishes a roster agent.
        refs = [s.split(".") for s in dict.fromkeys(re.findall(r"\{\{#([\w-]+(?:\.[\w-]+)+)#\}\}", task))]
        job = {
            "workflow_prompt": task,
            "previous_node_output_refs": [
                {"node_id": ref[0], "output": ref[1], "selector": ref} for ref in refs
            ],
        }
        body = {
            "variant": "workflow",
            "save_strategy": "node_job_only",
            "node_job": job,
            "binding": {"binding_type": "inline_agent"},
            "soul_lock": {"locked": False},
            "agent_soul": soul,
        }
        path = f"apps/{_uuid(app_id)}/workflows/draft/nodes/{_node_id(node_id)}/agent-composer"
        result = await self.request("PUT", path, body=body)
        if _tool_keys(soul) and _tool_keys(result.get("agent_soul") or {}) != _tool_keys(soul):
            raise Problem("Could not verify the inline API tools.")
        binding = result["binding"]
        if (
            binding.get("binding_type") != "inline_agent"
            or not binding.get("current_snapshot_id")
            or not binding.get("agent_id")
        ):
            raise Problem("Missing inline snapshot.")
        current = await self.draft(app_id)
        actual = _find(current["graph"], node_id)
        if actual["data"].get("agent_task") != task:
            raise Problem("Agent task changed while saving.")
        if _same_binding(actual["data"].get("agent_binding", {}), binding):
            return current
        if draft["hash"] != current["hash"]:
            raise Problem(_RELOAD)
        actual["data"]["agent_binding"] = _pick(binding, "binding_type", "agent_id", "current_snapshot_id")
        saved = await self._save(app_id, current, current["graph"])
        if not _same_binding(_find(saved["graph"], node_id)["data"]["agent_binding"], binding):
            raise Problem("Inline snapshot verification failed.")
        return saved

    async def run_workflow(self, app_id, inputs):
        draft = await self.draft(app_id)
        graph = draft["graph"]
        if not isinstance(inputs, dict) or not graph["nodes"]:
            raise Problem("Provide a saved workflow and a JSON object of inputs.")
        if _safe(inputs, self.sessions.secrets) != inputs:
            raise Problem("Remove credentials from the test event.")
        triggers = [n for n in graph["nodes"] if n["data"]["type"].startswith("trigger-")]
        path = f"apps/{_uuid(app_id)}/workflows/draft"
        if not triggers:
            result = await self.request("POST", path + "/run", body={"inputs": inputs})
        else:
            if len(triggers) != 1 or triggers[0]["data"]["type"] != "trigger-webhook":
                raise Problem("Debugging requires a single webhook trigger or a Start node.")
            result = await self._debug(app_id, triggers[0], inputs)
        summary = _pick(
            result,
            "run_id",
            "workflow_run_id",
            "status",
            "outputs",
            "error",
            "total_steps",
            "total_tokens",
            "elapsed_time",
        )
        failed = result.get("failed_node")
        if isinstance(failed, dict):
            summary["failed_node"] = _pick(failed, *_FAILED_NODE_FIELDS)
        return _short(summary, 6800, secrets=self.sessions.secrets)

    async def _debug(self, app_id, node, inputs):
        if (
            node["data"].get("method", "POST") != "POST"
            or node["data"].get("content_type", "application/json") != "application/json"
        ):
            raise Problem("Webhook debugging supports POST with a JSON body.")
        info = await self._webhook(app_id, node["id"])
        hook = _node_id(info["webhook_id"])
        path = f"apps/{_uuid(app_id)}/workflows/draft/trigger/run"
        body = {"node_id": node["id"]}
        # Arm the listener before sending the event. Never replay a previous event.
        ready = await self.request("POST", path, body=body)
        if ready.get("status") != "waiting":
            return {
                "status": "unknown",
                "error": "Another event was received. No test payload was sent. Check run history.",
            }
        # Ignore hostnames returned by Dify. Do not send session cookies to a trigger.
        url = self.sessions.url + "/triggers/webhook-debug/" + hook
        async with httpx.AsyncClient(**_options(self.sessions.ctx)) as sender:
            reply = await sender.post(url, json=inputs)
            if not 200 <= reply.status_code < 300:
                raise Problem("Debug event delivery failed. Check the debug listener and trigger route.")
        for _ in range(8):
            result = await self.request("POST", path, body=body)
            if result.get("status") != "waiting":
                return result
            await asyncio.sleep(0.5)
        return {"status": "unknown", "error": "Debug event sent once. Check run history before retrying."}

    async def get_run_logs(self, app_id, run_id):
        path = f"apps/{_uuid(app_id)}/workflow-runs"
        if not run_id:
            data = await self.request("GET", path, query={"triggered_from": "debugging", "limit": 5})
            return {
                "runs": [
                    _pick(
                        row,
                        "id",
                        "status",
                        "error",
                        "elapsed_time",
                        "total_steps",
                        "total_tokens",
                        "created_at",
                    )
                    for row in data["data"]
                ]
            }
        data = await self.request("GET", path + "/" + _uuid(run_id) + "/node-executions")
        secrets = self.sessions.secrets
        rows = [_trace_node(row, secrets=secrets) for row in data["data"]]
        return {
            "run_id": run_id,
            "steps": len(rows),
            "errors": _short([r for r in rows if r.get("error")][:5], secrets=secrets),
            "nodes": _short(rows[:30], 5000, secrets=secrets),
        }

    async def _state(self, agent_id):
        agent_id = _uuid(agent_id)
        state = await self.request("GET", "agent/" + agent_id + "/composer")
        if state["agent"]["id"] != agent_id or state["variant"] != "agent_app":
            raise Problem("Unexpected agent editor response.")
        return state

    async def list_agents(self, name, page):
        query = {"page": _page(page), "limit": 20}
        if name:
            query["name"] = _text(name, "name", 255)
        data = await self.request("GET", "agent", query=query)
        return {
            "agents": [_pick(a, "id", "name", "role", "active_config_is_published") for a in data["data"]],
            "has_more": bool(data.get("has_more")),
        }

    async def create_agent(self, name, description, role):
        body = {
            "name": _text(name, "name", 255),
            "description": _text(description, "description", 400, False),
            "role": _text(role, "role", 255, False),
        }
        result = await self.request("POST", "agent", body=body)
        agent_id = _uuid(result["id"])
        try:
            return {"created": True, **await self.get_agent(agent_id)}
        except (Problem, httpx.HTTPError, ValueError, KeyError, TypeError):
            return {"created": True, "agent_id": agent_id, "next": "Read the new draft with get_agent."}

    async def get_agent(self, agent_id):
        return _info(await self._state(agent_id))

    async def _validate_agent(self, agent_id, body):
        result = await self.request("POST", "agent/" + _uuid(agent_id) + "/composer/validate", body=body)
        return {
            "valid": not result["errors"] and result.get("result") == "success",
            "errors": _short(result["errors"], 1200, secrets=self.sessions.secrets),
            "warnings": _short(result.get("warnings", []), 900, secrets=self.sessions.secrets),
        }

    async def validate_agent(self, agent_id, system_prompt, provider, model):
        current = await self._state(agent_id)
        return await self._validate_agent(agent_id, _payload(current, system_prompt, provider, model))

    async def update_agent(self, agent_id, draft_hash, system_prompt, provider, model):
        if not (system_prompt or provider or model):
            raise Problem("Specify instructions or a model.")
        current = await self._state(agent_id)
        if _agent_hash(current) != draft_hash:
            raise Problem(_RELOAD)
        body = _payload(current, system_prompt, provider, model)
        return await self._save_agent(agent_id, draft_hash, body)

    async def _save_agent(self, agent_id, draft_hash, body):
        checked = await self._validate_agent(agent_id, body)
        if not checked["valid"]:
            return {"saved": False, **checked}
        # Composer lacks an atomic If-Match. Narrow the window for concurrent edits.
        if _agent_hash(await self._state(agent_id)) != draft_hash:
            raise Problem(_RELOAD)
        data = await self.request("PUT", "agent/" + _uuid(agent_id) + "/composer", body=body)
        if data["agent"]["id"] != agent_id:
            raise Problem(_UNKNOWN)
        info = _info(data)
        soul = body["agent_soul"]
        saved = (
            info["system_prompt"] == soul["prompt"]["system_prompt"]
            and info["model"] == soul["model"]["model"]
            and info["provider"] == soul["model"]["model_provider"]
            and _tool_keys(data["agent_soul"]) == _tool_keys(soul)
        )
        return {"saved": saved, **info, "warnings": checked["warnings"]}

    async def run_agent(self, agent_id, query):
        body = {
            "query": _text(query, "query", 32000),
            "inputs": {},
            "draft_type": "draft",
            "response_mode": "streaming",
        }
        result = await self.request("POST", f"agent/{_uuid(agent_id)}/chat-messages", body=body, agent=True)
        return _pick(result, "answer", "status", "error", "conversation_id", "message_id")

    async def get_agent_node(self, agent_id, task):
        state = await self._state(agent_id)
        _copy_soul(state)
        return {
            "mode": "draft_copy",
            "output": "text",
            "data": {
                "type": "agent",
                "version": "2",
                "agent_node_kind": "dify_agent",
                "title": state["agent"]["name"],
                "copy_from_agent_id": _uuid(agent_id),
                "agent_task": _text(task, "task", 16000),
            },
        }

    async def bind_agent(self, app_id, agent_id, node_id, task, draft_hash):
        state = await self._state(agent_id)
        if not state.get("active_config_is_published"):
            raise Problem("A live link requires a published agent. Use get_agent_node for a draft copy.")
        draft = await self.draft(app_id)
        if draft["hash"] != draft_hash:
            raise Problem(_RELOAD)
        node = _find(draft["graph"], node_id)
        if not _v2(node["data"]):
            raise Problem("Select an existing Agent v2 node.")
        binding = {"binding_type": "roster_agent", "agent_id": _uuid(agent_id)}
        node["data"].update(agent_binding=binding, agent_task=_text(task, "task", 16000))
        actual = await self._save(app_id, draft, draft["graph"])
        data = _find(actual["graph"], node_id)["data"]
        return {
            "saved": _same_binding(data.get("agent_binding", {}), binding)
            and data.get("agent_task") == task.strip(),
            "node_id": node_id,
            "draft_hash": actual["hash"],
        }


def _page(value):
    if type(value) is not int or not 1 <= value <= 99999:
        raise Problem("Page numbers start at one.")
    return value


def _agent_hash(state):
    config = _pick(
        state, "agent", "draft", "agent_soul", "active_config_snapshot", "active_config_is_published"
    )
    return hashlib.sha256(json.dumps(config, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _info(state):
    agent = state["agent"]
    soul = state["agent_soul"]
    model = soul.get("model") or {}
    return {
        "agent_id": _uuid(agent["id"]),
        **_pick(agent, "name", "description", "role"),
        "system_prompt": (soul.get("prompt") or {}).get("system_prompt", ""),
        "provider": model.get("model_provider"),
        "model": model.get("model"),
        "tools_count": sum(len(v or []) for v in (soul.get("tools") or {}).values()),
        "api_tools": _api_bindings(soul),
        "current_config_published": bool(state.get("active_config_is_published")),
        "draft_hash": _agent_hash(state),
    }


def _payload(state, system_prompt, provider, model):
    soul = copy.deepcopy(state["agent_soul"])
    soul.pop("config_files", None)
    if system_prompt:
        soul["prompt"] = {
            **(soul.get("prompt") or {}),
            "system_prompt": _text(system_prompt, "system_prompt", 60000),
        }
    if model or provider:
        provider = _text(provider, "provider", 255)
        model = _text(model, "model", 255)
        if not re.fullmatch(r"[\w.-]+/[\w.-]+/[\w.-]+", provider):
            raise Problem("Choose the exact provider from list_models.")
        previous = soul.get("model") or {}
        if (previous.get("model_provider"), previous.get("model")) != (provider, model):
            soul["model"] = {
                "plugin_id": provider.rsplit("/", 1)[0],
                "model_provider": provider,
                "model": model,
                "model_settings": {},
            }
    if not (soul.get("model") or {}).get("model"):
        raise Problem("Choose a provider and model with list_models.")
    return {"variant": "agent_app", "agent_soul": soul, "save_strategy": "save_to_current_version"}


def _copy_soul(state):
    info, soul = _info(state), state["agent_soul"]
    if not info["model"] or not info["system_prompt"]:
        raise Problem("Configure the agent model and instructions before copying it.")
    if (
        any(soul.get(k) for k in ("config_files", "config_skills", "app_variables"))
        or any(any((soul.get(k) or {}).values()) for k in ("knowledge", "human", "env"))
    ):
        raise Problem(
            "Cannot copy resources other than API tools. Link a published agent with bind_agent."
        )
    tools = soul.get("tools") or {}
    copies = []
    for t in tools.get("dify_tools") or []:
        if (
            t.get("provider_type") != "api" or not t.get("tool_name") or not t.get("enabled")
            or t.get("credential_type") not in ("unauthorized", None)
            or any(t.get(k) for k in ("credential_id", "credential_ref", "runtime_parameters", "plugin_id"))
        ):
            raise Problem("Only enabled API tools without private configuration can be copied.")
        copies.append({
            **_pick(t, "provider", "tool_name", "name", "description", "max_calls_per_run"),
            "provider_type": "api", "provider_id": _uuid(t["provider_id"]),
            "enabled": True, "credential_type": "unauthorized", "runtime_parameters": {},
        })
    if len(copies) != info["tools_count"]:
        raise Problem("Only API tools are supported for an inline agent copy.")
    return {
        **({"tools": {"dify_tools": copies}} if copies else {}),
        "prompt": {"system_prompt": info["system_prompt"]},
        "model": _pick(soul["model"], "model", "plugin_id", "model_provider", "model_settings"),
    }


def _find(graph, node_id):
    node_id = _node_id(node_id)
    for node in graph["nodes"]:
        if node["id"] == node_id:
            return node
    raise Problem("Select an existing node from get_workflow.")


def _same_binding(actual, expected):
    return all(
        actual.get(k) == expected[k]
        for k in ("agent_id", "binding_type", "current_snapshot_id")
        if k in expected
    )


def _v2(data):
    return (
        data.get("type") == "agent"
        and str(data.get("version")) == "2"
        and data.get("agent_node_kind") == "dify_agent"
    )


def _restore_graph(graph, original, secrets):
    """Only restore an unchanged masked field on the same node. Reject new plaintext secrets."""
    by_id = {n["id"]: n for n in original["nodes"]}

    def restore(new, old):
        if isinstance(new, dict):
            return {k: restore(v, old.get(k) if isinstance(old, dict) else None) for k, v in new.items()}
        if isinstance(new, list):
            return [
                restore(v, old[i] if isinstance(old, list) and i < len(old) else None)
                for i, v in enumerate(new)
            ]
        if new == _REDACTED and old is not None:
            return old
        if isinstance(new, str) and (_REDACTED in new or _safe(new, secrets) != new):
            raise Problem("Do not submit secrets or partially masked fields.")
        return new

    for node in graph.get("nodes", []):
        old = by_id.get(node.get("id"), {})
        if old.get("data", {}).get("type") != node["data"]["type"]:
            old = {}
        # A secret from an HTTP node must never move to a new destination.
        if old and _safe(old, secrets) != old and old["data"]["type"] != "trigger-webhook":
            if _safe(old, secrets) != node:
                raise Problem("Edit nodes with masked credentials directly in Dify.")
            node.update(copy.deepcopy(old))
        else:
            node.update(restore(node, old))
            if _safe(node, secrets) != node and node["data"]["type"] != "trigger-webhook":
                raise Problem("Configure credentials in Dify.")


def _complete_graph(graph):
    """Supply editor layout and webhook defaults when the model sends a minimal graph."""
    types = {node["id"]: node["data"]["type"] for node in graph["nodes"]}
    graph.setdefault("viewport", {"x": 0, "y": 0, "zoom": 1})
    for i, node in enumerate(graph["nodes"]):
        data = node["data"]
        node.setdefault("type", "custom")
        node.setdefault("position", {"x": 80 + i * 340, "y": 240})
        node.setdefault("sourcePosition", "right")
        node.setdefault("targetPosition", "left")
        data.setdefault("title", data["type"].replace("-", " ").title())
        if data["type"] == "trigger-webhook":
            defaults = {
                "headers": [],
                "body": [],
                "params": [],
                "async_mode": True,
                "status_code": 200,
                "response_body": "",
                "method": "POST",
                "content_type": "application/json",
                "variables": [
                    {
                        "variable": "_webhook_raw",
                        "label": "raw",
                        "value_type": "object",
                        "value_selector": [],
                        "required": True,
                    }
                ],
            }
            for field, value in defaults.items():
                data.setdefault(field, value)
        if data["type"] == "start":
            data.setdefault("variables", [])
    for edge in graph["edges"]:
        edge.setdefault("type", "custom")
        edge.setdefault("sourceHandle", "source")
        edge.setdefault("targetHandle", "target")
        edge.setdefault("data", {}).update(sourceType=types[edge["source"]], targetType=types[edge["target"]])


def _issues(graph):
    """Check graph structure without executing a node or replacing server validation."""
    if (
        not isinstance(graph, dict)
        or not isinstance(graph.get("nodes"), list)
        or not isinstance(graph.get("edges"), list)
    ):
        return ["Supply a graph object with nodes and edges arrays."]
    if not 1 <= len(graph["nodes"]) <= 500 or len(graph["edges"]) > 2000:
        return ["Provide 1 to 500 nodes and at most 2,000 edges."]
    errors, nodes, starts, ends = [], {}, [], []
    for node in graph["nodes"]:
        if not isinstance(node, dict) or not isinstance(node.get("data"), dict):
            return ["Every node needs id and data fields."]
        try:
            key = _node_id(node.get("id"))
        except Problem as exc:
            return [str(exc)]
        if key in nodes:
            return ["Duplicate node ID: " + key]
        data = node["data"]
        kind = data.get("type")
        if not isinstance(kind, str) or not kind:
            return ["Missing data.type on node " + key]
        nodes[key] = set()
        if kind == "start" or kind.startswith("trigger-"):
            starts.append(key)
        if kind == "end":
            ends.append(key)
        if data.get("copy_from_agent_id") or kind == "agent":
            if not _v2(data):
                errors.append(key + " must be an Agent v2 node.")
            binding = data.get("agent_binding") or {}
            try:
                if data.get("copy_from_agent_id"):
                    _uuid(data["copy_from_agent_id"])
                elif binding.get("binding_type") in ("roster_agent", "inline_agent"):
                    _uuid(binding.get("agent_id"))
                    if binding["binding_type"] == "inline_agent":
                        _uuid(binding.get("current_snapshot_id"))
                else:
                    errors.append(key + " needs get_agent_node data or an existing agent binding.")
                _text(data.get("agent_task"), "agent_task", 16000)
            except (Problem, AttributeError):
                errors.append(key + " has incomplete agent identifiers or task.")
    if len(starts) != 1 or not ends:
        errors.append("Use exactly one Start or trigger and at least one End output.")
    edge_ids = set()
    for edge in graph["edges"]:
        if (
            not isinstance(edge, dict)
            or not isinstance(edge.get("id"), str)
            or not edge["id"]
            or edge["id"] in edge_ids
        ):
            return errors + ["Every edge needs a unique string id."]
        edge_ids.add(edge["id"])
        a, b = edge.get("source"), edge.get("target")
        if not isinstance(a, str) or not isinstance(b, str) or a not in nodes or b not in nodes or a == b:
            return errors + ["Edges must connect two different existing nodes."]
        nodes[a].add(b)
    todo, seen = list(starts), set()
    while todo:
        key = todo.pop()
        if key not in seen:
            seen.add(key)
            todo.extend(nodes[key])
    for key in nodes.keys() - seen:
        errors.append("Unreachable node " + key)
    incoming = dict.fromkeys(nodes, 0)
    for targets in nodes.values():
        for target in targets:
            incoming[target] += 1
    ready = [key for key, count in incoming.items() if not count]
    while ready:
        for key in nodes[ready.pop()]:
            incoming[key] -= 1
            if not incoming[key]:
                ready.append(key)
    if any(incoming.values()):
        errors.append("Remove cycles from the top-level graph.")
    if any(nodes[key] for key in ends):
        errors.append("End nodes cannot have outgoing edges.")
    for node in graph["nodes"]:
        for source in re.findall(r"\{\{#([\w-]+)\.", json.dumps(node["data"])):
            if source not in nodes and source not in ("sys", "env", "conversation"):
                errors.append(node["id"] + " references missing node " + source)
        if node["data"]["type"] == "end":
            for output in node["data"].get("outputs", []):
                selector = output.get("value_selector") if isinstance(output, dict) else None
                if (
                    not isinstance(selector, list)
                    or len(selector) < 2
                    or selector[0] not in {*nodes, "sys", "env", "conversation"}
                ):
                    errors.append(node["id"] + " has an invalid output selector.")
    return errors


class Tools:
    UserValves = PersonalSettings

    async def _invoke(self, user, tool_id, method, *args, app_id=None):
        sessions = None
        try:
            sessions = Sessions(user, tool_id)
            async with httpx.AsyncClient(**_options(sessions.ctx)) as http:
                client = Console(http, sessions)
                await client.connect()
                if app_id is not None:
                    app_id = _uuid(app_id)
                    await client.check_app(app_id)
                    args = (app_id, *args)
                result = await method(client, *args)
        except Problem as exc:
            result = {"error": str(exc)}
        except (httpx.HTTPError, TimeoutError):
            result = {"error": "Console connection failed. " + _UNKNOWN}
        except Exception:
            # Raw validation errors and HTTP exceptions can include credentials or URLs.
            result = {"error": "Unexpected configuration, graph or Dify response. " + _UNKNOWN}
        return json.dumps(_safe(result, sessions.secrets if sessions else ()), ensure_ascii=False)

    async def read_api_docs(self, docs_url: str, __user__: dict = None, __id__: str = "") -> str:
        """Read approved GET operations and parameters from an API's Swagger /docs or /openapi.json URL."""
        return await self._invoke(__user__, __id__, Console.read_api_docs, docs_url)

    async def list_api_tools(self, __user__: dict = None, __id__: str = "") -> str:
        """List custom OpenAPI tools and their unique refs in the Dify workspace."""
        return await self._invoke(__user__, __id__, Console.list_api_tools)

    async def create_api_tool(
        self, docs_url: str, operation_id: str, provider_name: str, tool_name: str = "",
        __user__: dict = None, __id__: str = ""
    ) -> str:
        """Create a workspace Swagger API tool from one GET operation_id in read_api_docs. Use its docs URL,
        a new provider_name and optionally a short tool_name. Returns a ref for add_agent_tools. Does not run it."""
        return await self._invoke(__user__, __id__, Console.create_api_tool, docs_url, operation_id, provider_name, tool_name)

    async def add_agent_tools(
        self, agent_id: str, draft_hash: str, tools: list[str], __user__: dict = None, __id__: str = ""
    ) -> str:
        """Attach API tool refs or unique tool names to a standalone agent draft. Preserve existing tools.
        Attach them before copying the agent into a workflow with get_agent_node."""
        return await self._invoke(__user__, __id__, Console.add_agent_tools, agent_id, draft_hash, tools)

    async def list_models(
        self, query: str = "", page: int = 1, __user__: dict = None, __id__: str = ""
    ) -> str:
        """List active Dify language models. Use the exact provider and name in agent settings."""
        return await self._invoke(__user__, __id__, Console.list_models, query, page)

    async def list_workflows(
        self, name: str = "", page: int = 1, __user__: dict = None, __id__: str = ""
    ) -> str:
        """Find workflow apps in the current workspace by name. Each id is an app_id."""
        return await self._invoke(__user__, __id__, Console.list_workflows, name, page)

    async def create_workflow(self, name: str, __user__: dict = None, __id__: str = "") -> str:
        """Create an empty Dify workflow. Read get_workflow before editing."""
        return await self._invoke(__user__, __id__, Console.create_workflow, name)

    async def get_workflow(
        self, app_id: str, offset: int = 0, __user__: dict = None, __id__: str = ""
    ) -> str:
        """Read a draft graph and draft_hash. Join graph_json pages using next_offset only while the hash matches."""
        return await self._invoke(__user__, __id__, Console.get_workflow, offset, app_id=app_id)

    async def validate_workflow(
        self, app_id: str, graph: dict, __user__: dict = None, __id__: str = ""
    ) -> str:
        """Check a full JSON graph locally without saving. Nodes need id and data.type. Edges need id, source and target."""
        return await self._invoke(__user__, __id__, Console.validate_workflow, graph, app_id=app_id)

    async def update_workflow(
        self, app_id: str, graph: dict, draft_hash: str, __user__: dict = None, __id__: str = ""
    ) -> str:
        """Save the complete JSON graph using the latest draft_hash. Use trigger-webhook for POST JSON, get_agent_node data for Agent v2 and end for output. Never publish."""
        return await self._invoke(__user__, __id__, Console.update_workflow, graph, draft_hash, app_id=app_id)

    async def run_workflow(self, app_id: str, inputs: dict, __user__: dict = None, __id__: str = "") -> str:
        """Run an authorized draft test. Inputs are Start variables or a single POST webhook JSON event. External effects are real."""
        return await self._invoke(__user__, __id__, Console.run_workflow, inputs, app_id=app_id)

    async def get_run_logs(
        self, app_id: str, run_id: str = "", __user__: dict = None, __id__: str = ""
    ) -> str:
        """List five recent debug runs or inspect a run by ID for node errors, webhook output fields and agent tool activity."""
        return await self._invoke(__user__, __id__, Console.get_run_logs, run_id, app_id=app_id)

    async def list_agents(
        self, name: str = "", page: int = 1, __user__: dict = None, __id__: str = ""
    ) -> str:
        """Find standalone Dify agents in the roster. Each id is an agent_id."""
        return await self._invoke(__user__, __id__, Console.list_agents, name, page)

    async def create_agent(
        self, name: str, description: str = "", role: str = "", __user__: dict = None, __id__: str = ""
    ) -> str:
        """Create a standalone agent draft. Configure it using update_agent."""
        return await self._invoke(__user__, __id__, Console.create_agent, name, description, role)

    async def get_agent(self, agent_id: str, __user__: dict = None, __id__: str = "") -> str:
        """Read a standalone agent's instructions, model, publication state and draft_hash."""
        return await self._invoke(__user__, __id__, Console.get_agent, agent_id)

    async def validate_agent(
        self,
        agent_id: str,
        system_prompt: str = "",
        provider: str = "",
        model: str = "",
        __user__: dict = None,
        __id__: str = "",
    ) -> str:
        """Ask Dify to validate the current or proposed agent configuration without saving."""
        return await self._invoke(
            __user__, __id__, Console.validate_agent, agent_id, system_prompt, provider, model
        )

    async def update_agent(
        self,
        agent_id: str,
        draft_hash: str,
        system_prompt: str = "",
        provider: str = "",
        model: str = "",
        __user__: dict = None,
        __id__: str = "",
    ) -> str:
        """Save agent instructions or a provider and model from list_models using the latest agent draft_hash."""
        return await self._invoke(
            __user__, __id__, Console.update_agent, agent_id, draft_hash, system_prompt, provider, model
        )

    async def run_agent(self, agent_id: str, query: str, __user__: dict = None, __id__: str = "") -> str:
        """Preview an agent draft if supported on this Dify deployment."""
        return await self._invoke(__user__, __id__, Console.run_agent, agent_id, query)

    async def get_agent_node(self, agent_id: str, task: str, __user__: dict = None, __id__: str = "") -> str:
        """Prepare data for a new Agent v2 node. Pass it unchanged to update_workflow to copy its model, instructions and API tools. Output is text."""
        return await self._invoke(__user__, __id__, Console.get_agent_node, agent_id, task)

    async def bind_agent(
        self,
        app_id: str,
        agent_id: str,
        node_id: str,
        task: str,
        draft_hash: str,
        __user__: dict = None,
        __id__: str = "",
    ) -> str:
        """Link an existing Agent v2 node to a published roster agent using the workflow draft_hash."""
        return await self._invoke(
            __user__, __id__, Console.bind_agent, agent_id, node_id, task, draft_hash, app_id=app_id
        )
