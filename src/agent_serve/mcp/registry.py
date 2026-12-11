"""Stateless MCP 2026-07-28 Streamable HTTP client: discovery + TTL tool cache.

Spec: https://modelcontextprotocol.io/specification/2026-07-28

No ``initialize`` handshake, no ``Mcp-Session-Id``: every POST is independent
and carries ``MCP-Protocol-Version``, ``Mcp-Method``, conditional ``Mcp-Name``
(``params.name`` for tools/call|prompts/get, ``params.uri`` for
resources/read), and the ``io.modelcontextprotocol/*`` ``_meta`` triple.
``tools/list`` / ``server/discover`` results honor server-advertised
``ttlMs`` with a bounded LRU client cache and manual invalidation. MRTR
``input_required`` results surface verbatim so callers can retry with
``inputResponses`` + echoed ``requestState``.
"""

from __future__ import annotations

import base64
import json
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

import httpx

PROTOCOL_VERSION = "2026-07-28"
ACCEPT_HEADER = "application/json, text/event-stream"
META_PROTOCOL_VERSION = "io.modelcontextprotocol/protocolVersion"
META_CLIENT_INFO = "io.modelcontextprotocol/clientInfo"
META_CLIENT_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"
HEADER_MISMATCH_CODE = -32020
_NAME_REQUIRED_METHODS = frozenset({"tools/call", "prompts/get", "resources/read"})
_TOKEN_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_B64_PREFIX = "=?base64?"
_B64_SUFFIX = "?="


class McpError(Exception):
    """Base error carrying a JSON-RPC error code."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class McpProtocolError(McpError):
    """Protocol-level JSON-RPC error response from the server."""


class McpHeaderMismatchError(McpProtocolError):
    """HTTP 400 / code -32020: headers do not match the JSON-RPC body."""

    def __init__(self, message: str) -> None:
        super().__init__(HEADER_MISMATCH_CODE, message)


class McpHttpError(McpError):
    """Non-JSON-RPC HTTP failure (transport-level)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(status, message)
        self.status = status


def encode_header_value(value: str) -> str:
    """Encode a header value per spec Value Encoding (Base64 sentinel)."""
    unsafe = (
        value != value.strip()
        or any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in value)
        or (value.startswith(_B64_PREFIX) and value.endswith(_B64_SUFFIX))
    )
    if not unsafe:
        return value
    encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
    return f"{_B64_PREFIX}{encoded}{_B64_SUFFIX}"


def decode_header_value(value: str) -> str:
    """Decode a Base64-sentinel header value; plain values pass through."""
    if value.startswith(_B64_PREFIX) and value.endswith(_B64_SUFFIX):
        inner = value[len(_B64_PREFIX) : -len(_B64_SUFFIX)]
        return base64.b64decode(inner.encode("ascii")).decode("utf-8")
    return value


def assert_header_safe(name: str, value: str) -> None:
    """Reject CR/LF control characters in a header value (header injection)."""
    if "\r" in value or "\n" in value:
        raise ValueError(f"CR/LF control character in header {name!r}")


def mcp_name_for(method: str, params: dict[str, Any]) -> str | None:
    """Source value for the Mcp-Name header, or None when not required."""
    if method == "resources/read":
        uri = params.get("uri")
        return uri if isinstance(uri, str) else None
    if method in _NAME_REQUIRED_METHODS:
        name = params.get("name")
        return name if isinstance(name, str) else None
    return None


def _invalid_header_annotations(schema: Any) -> bool:
    """True if any ``x-mcp-header`` annotation violates spec constraints.

    Only properties statically reachable via ``properties`` chains count;
    annotations must be unique (case-insensitive) field-name tokens on
    string/integer/boolean parameters (``number`` is not permitted).
    """
    seen: set[str] = set()
    invalid = False

    def walk(props: dict[str, Any]) -> None:
        nonlocal invalid
        for prop_schema in props.values():
            if not isinstance(prop_schema, dict):
                continue
            annotation = prop_schema.get("x-mcp-header")
            if annotation is not None:
                key = annotation.lower() if isinstance(annotation, str) else ""
                if (
                    not isinstance(annotation, str)
                    or not _TOKEN_RE.match(annotation)
                    or key in seen
                    or prop_schema.get("type") not in ("string", "integer", "boolean")
                ):
                    invalid = True
                seen.add(key)
            sub = prop_schema.get("properties")
            if isinstance(sub, dict):
                walk(sub)

    if isinstance(schema, dict):
        props = schema.get("properties")
        if isinstance(props, dict):
            walk(props)
    return invalid


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    """One tool from ``tools/list`` (invalid header annotations excluded)."""

    name: str
    input_schema: dict[str, Any]
    description: str = ""
    title: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ToolDefinition:
        schema = raw.get("inputSchema")
        return cls(
            name=str(raw["name"]),
            input_schema=schema if isinstance(schema, dict) else {},
            description=str(raw.get("description", "")),
            title=str(raw.get("title", "")),
        )


@dataclass(frozen=True, slots=True)
class DiscoverResult:
    """``server/discover`` result: versions, capabilities, identity, cache hints."""

    supported_versions: tuple[str, ...]
    capabilities: dict[str, Any]
    server_name: str = ""
    server_version: str = ""
    instructions: str = ""
    ttl_ms: int | None = None
    cache_scope: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolCallResult:
    """``tools/call`` result, complete or MRTR ``input_required``."""

    result_type: str
    content: tuple[dict[str, Any], ...] = ()
    structured_content: Any = None
    is_error: bool = False
    input_requests: dict[str, Any] = field(default_factory=dict)
    request_state: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def input_required(self) -> bool:
        """True when the server needs inputResponses before completing."""
        return self.result_type == "input_required"

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ToolCallResult:
        content = raw.get("content")
        requests = raw.get("inputRequests")
        state = raw.get("requestState")
        return cls(
            result_type=str(raw.get("resultType", "complete")),
            content=tuple(content) if isinstance(content, list) else (),
            structured_content=raw.get("structuredContent"),
            is_error=bool(raw.get("isError", False)),
            input_requests=requests if isinstance(requests, dict) else {},
            request_state=state if isinstance(state, str) else None,
            raw=raw,
        )


@dataclass(slots=True)
class _CacheEntry:
    value: Any
    expires_at: float


class McpRegistryClient:
    """Stateless Streamable HTTP client with a bounded TTL list cache.

    ``clock`` is injectable for deterministic expiry tests. The cache holds
    at most ``max_cached_servers`` entries per kind (LRU eviction) so a
    misbehaving server's ``ttlMs`` cannot grow memory without bound.
    """

    def __init__(
        self,
        base_url: str,
        *,
        client_name: str = "agent-serve",
        client_version: str = "2.0.0",
        capabilities: dict[str, Any] | None = None,
        protocol_version: str = PROTOCOL_VERSION,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 30.0,
        clock: Any = None,
        max_cached_servers: int = 32,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.client_name = client_name
        self.client_version = client_version
        self.capabilities = capabilities or {}
        self.protocol_version = protocol_version
        self._transport = transport
        self._timeout = timeout
        self._clock = clock if clock is not None else time.monotonic
        self._max_cached = max(1, max_cached_servers)
        self._next_id = 0
        self._cache: OrderedDict[str, _CacheEntry] = OrderedDict()

    # -- request construction -------------------------------------------------

    def build_meta(self) -> dict[str, Any]:
        """The required ``_meta`` triple for every request."""
        return {
            META_PROTOCOL_VERSION: self.protocol_version,
            META_CLIENT_INFO: {"name": self.client_name, "version": self.client_version},
            META_CLIENT_CAPABILITIES: self.capabilities,
        }

    def build_headers(self, method: str, params: dict[str, Any]) -> dict[str, str]:
        """Spec headers for one request; Mcp-Name when the method requires it."""
        headers = {
            "Accept": ACCEPT_HEADER,
            "Content-Type": "application/json",
            "MCP-Protocol-Version": self.protocol_version,
            "Mcp-Method": method,
        }
        name = mcp_name_for(method, params)
        if name is not None:
            headers["Mcp-Name"] = encode_header_value(name)
        for key, value in headers.items():
            assert_header_safe(key, value)
        return headers

    def _cache_get(self, key: str) -> Any:
        entry = self._cache.get(key)
        if entry is None:
            return None
        if self._clock() >= entry.expires_at:
            del self._cache[key]
            return None
        self._cache.move_to_end(key)
        return entry.value

    def _cache_put(self, key: str, value: Any, ttl_ms: int | None) -> None:
        if not ttl_ms or ttl_ms <= 0:
            return
        self._cache[key] = _CacheEntry(value, self._clock() + ttl_ms / 1000.0)
        self._cache.move_to_end(key)
        while len(self._cache) > self._max_cached:
            self._cache.popitem(last=False)

    def invalidate_cache(self) -> None:
        """Drop all cached discover/list results (manual invalidation)."""
        self._cache.clear()

    # -- transport ------------------------------------------------------------

    async def _request(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._next_id += 1
        request_id = self._next_id
        body_params = dict(params)
        body_params.setdefault("_meta", self.build_meta())
        body: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": body_params,
        }
        headers = self.build_headers(method, body_params)
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as client:
            response = await client.post(f"{self.base_url}/mcp", json=body, headers=headers)
        payload = self._parse_payload(response, request_id)
        error = payload.get("error")
        if isinstance(error, dict):
            code = int(error.get("code", -32603))
            message = str(error.get("message", "MCP error"))
            if code == HEADER_MISMATCH_CODE:
                raise McpHeaderMismatchError(message)
            raise McpProtocolError(code, message)
        result = payload.get("result")
        if not isinstance(result, dict):
            raise McpProtocolError(-32700, "response missing result object")
        return result

    @staticmethod
    def _parse_payload(response: httpx.Response, request_id: int) -> dict[str, Any]:
        content_type = response.headers.get("content-type", "")
        if "text/event-stream" in content_type:
            payload: dict[str, Any] = {}
            for line in response.text.splitlines():
                if not line.startswith("data:"):
                    continue
                try:
                    candidate = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                if not isinstance(candidate, dict):
                    continue
                if candidate.get("id") == request_id:
                    payload = candidate
                elif not payload and ("result" in candidate or "error" in candidate):
                    payload = candidate
            if payload:
                return payload
            raise McpHttpError(response.status_code, "empty SSE stream")
        if response.status_code >= 400:
            try:
                parsed_http = response.json()
            except Exception:
                parsed_http = None
            if isinstance(parsed_http, dict) and isinstance(parsed_http.get("error"), dict):
                return parsed_http
            raise McpHttpError(
                response.status_code, f"HTTP {response.status_code}: {response.text[:200]}"
            )
        try:
            parsed_json = response.json()
        except ValueError as exc:  # malformed body: protocol error, never raw
            raise McpProtocolError(-32700, "response is not valid JSON") from exc
        if not isinstance(parsed_json, dict):
            raise McpProtocolError(-32700, "response is not a JSON object")
        return parsed_json

    # -- operations -----------------------------------------------------------

    async def discover(self, *, force_refresh: bool = False) -> DiscoverResult:
        """Call ``server/discover`` (cached per advertised ``ttlMs``)."""
        cached = None if force_refresh else self._cache_get("discover")
        if cached is not None:
            return cached
        raw = await self._request("server/discover", {})
        meta = raw.get("_meta") if isinstance(raw.get("_meta"), dict) else {}
        info = meta.get(META_SERVER_INFO) if isinstance(meta, dict) else {}
        if not isinstance(info, dict):
            info = {}
        versions = raw.get("supportedVersions")
        result = DiscoverResult(
            supported_versions=tuple(versions) if isinstance(versions, list) else (),
            capabilities=raw.get("capabilities", {})
            if isinstance(raw.get("capabilities"), dict)
            else {},
            server_name=str(info.get("name", "")),
            server_version=str(info.get("version", "")),
            instructions=str(raw.get("instructions", "")),
            ttl_ms=raw.get("ttlMs") if isinstance(raw.get("ttlMs"), int) else None,
            cache_scope=raw.get("cacheScope") if isinstance(raw.get("cacheScope"), str) else None,
            raw=raw,
        )
        self._cache_put("discover", result, result.ttl_ms)
        return result

    async def list_tools(self, *, force_refresh: bool = False) -> list[ToolDefinition]:
        """Call ``tools/list`` (all pages); cached per advertised ``ttlMs``."""
        cached = None if force_refresh else self._cache_get("tools")
        if cached is not None:
            return list(cached)
        raw_tools: list[dict[str, Any]] = []
        ttl_ms: int | None = None
        cursor: str | None = None
        while True:
            params: dict[str, Any] = {}
            if cursor is not None:
                params["cursor"] = cursor
            raw = await self._request("tools/list", params)
            if ttl_ms is None and isinstance(raw.get("ttlMs"), int):
                ttl_ms = raw["ttlMs"]
            page = raw.get("tools")
            if isinstance(page, list):
                raw_tools.extend(t for t in page if isinstance(t, dict))
            cursor = raw.get("nextCursor") if isinstance(raw.get("nextCursor"), str) else None
            if not cursor:
                break
        tools = [
            ToolDefinition.from_dict(t)
            for t in raw_tools
            if not _invalid_header_annotations(t.get("inputSchema"))
        ]
        self._cache_put("tools", tuple(tools), ttl_ms)
        return tools

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
    ) -> ToolCallResult:
        """Call ``tools/call``; MRTR retries attach inputResponses/requestState."""
        params: dict[str, Any] = {"name": name, "arguments": arguments or {}}
        if input_responses is not None:
            params["inputResponses"] = input_responses
        if request_state is not None:
            params["requestState"] = request_state
        return ToolCallResult.from_dict(await self._request("tools/call", params))

    async def get_prompt(
        self, name: str, arguments: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Call ``prompts/get`` (Mcp-Name sourced from ``params.name``)."""
        return await self._request("prompts/get", {"name": name, "arguments": arguments or {}})

    async def read_resource(self, uri: str) -> dict[str, Any]:
        """Call ``resources/read`` (Mcp-Name sourced from ``params.uri``)."""
        return await self._request("resources/read", {"uri": uri})

    async def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Generic POST for any other method (e.g. ``subscriptions/listen``)."""
        return await self._request(method, params or {})
