"""Schema-validated MCP tool router + server-side header/Origin guards.

Client side: intercepts model-generated tool calls BEFORE dispatch —
strict JSON-Schema argument validation against the cached ``inputSchema``,
per-session allowlists, per-turn call caps, per-tool timeouts, and
identical-call loop detection (repeated tool+arguments signatures abort).

Server side: Origin validation (HTTP 403 on invalid Origin, loopback
default trust), CR/LF header hygiene, and header-to-body parity returning
code ``-32020`` (``HeaderMismatch``) per the 2026-07-28 spec.

Schema validation is a dependency-free subset of JSON Schema 2020-12
covering the keywords reference tools use: ``$ref`` (local), ``type``,
``enum``, ``const``, ``required``, ``properties``,
``additionalProperties``, ``items``, length/item bounds, numeric bounds,
``pattern``, and ``allOf``/``anyOf``/``oneOf``/``not``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlparse

from .registry import (
    HEADER_MISMATCH_CODE,
    META_PROTOCOL_VERSION,
    ToolCallResult,
    ToolDefinition,
    assert_header_safe,
    decode_header_value,
    mcp_name_for,
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_NAME_REQUIRED_METHODS = frozenset({"tools/call", "prompts/get", "resources/read"})


class ToolRouterError(Exception):
    """Base class for router rejections (call never dispatched upstream)."""


class SchemaValidationError(ToolRouterError):
    """Arguments violate the tool's ``inputSchema``."""

    def __init__(self, message: str, path: str = "$") -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.detail = message


class ToolNotAllowedError(ToolRouterError):
    """Tool is not on the session's allowlist."""


class UnknownToolError(ToolRouterError):
    """Tool is absent from the server's cached tool list."""


class MaxToolCallsExceededError(ToolRouterError):
    """Per-turn tool-call cap reached for this session."""


class LoopDetectedError(ToolRouterError):
    """Identical tool+arguments repeated past the loop threshold."""


class ToolTimeoutError(ToolRouterError):
    """Upstream call exceeded its per-tool timeout."""


class HeaderHygieneError(ToolRouterError, ValueError):
    """CR/LF control character in a header value."""


class OriginForbiddenError(ToolRouterError):
    """Invalid ``Origin`` header; maps to HTTP 403."""

    status = 403

    def __init__(self, origin: str) -> None:
        super().__init__(f"invalid Origin: {origin!r}")
        self.origin = origin


class HeaderMismatchError(ToolRouterError):
    """Header/body parity failure; HTTP 400, JSON-RPC code -32020."""

    status = 400
    code = HEADER_MISMATCH_CODE

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


# ---------------------------------------------------------------------------
# JSON Schema subset validation
# ---------------------------------------------------------------------------


def _type_matches(instance: Any, type_name: str) -> bool:
    if type_name == "object":
        return isinstance(instance, dict)
    if type_name == "array":
        return isinstance(instance, list)
    if type_name == "string":
        return isinstance(instance, str)
    if type_name == "integer":
        return isinstance(instance, int) and not isinstance(instance, bool)
    if type_name == "number":
        return isinstance(instance, (int, float)) and not isinstance(instance, bool)
    if type_name == "boolean":
        return isinstance(instance, bool)
    if type_name == "null":
        return instance is None
    return True  # unknown type names are annotations, not constraints


def _resolve_ref(ref: str, root: dict[str, Any]) -> dict[str, Any] | None:
    if not ref.startswith("#/"):
        return None
    node: Any = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, dict) else None


def _validate(instance: Any, schema: Any, root: dict[str, Any], path: str) -> None:
    if isinstance(schema, bool):
        if not schema:
            raise SchemaValidationError("value not allowed (false schema)", path)
        return
    if not isinstance(schema, dict):
        return
    ref = schema.get("$ref")
    if isinstance(ref, str):
        target = _resolve_ref(ref, root)
        if target is not None:
            _validate(instance, target, root, path)
    expected = schema.get("type")
    if isinstance(expected, str):
        expected_types = [expected]
    elif isinstance(expected, list):
        expected_types = [t for t in expected if isinstance(t, str)]
    else:
        expected_types = []
    if expected_types and not any(_type_matches(instance, t) for t in expected_types):
        raise SchemaValidationError(
            f"expected type {'|'.join(expected_types)}, got {type(instance).__name__}",
            path,
        )
    if "const" in schema and instance != schema["const"]:
        raise SchemaValidationError(f"must equal {schema['const']!r}", path)
    enum = schema.get("enum")
    if isinstance(enum, list) and instance not in enum:
        raise SchemaValidationError(f"must be one of {enum!r}", path)
    if isinstance(instance, dict):
        _validate_object(instance, schema, root, path)
    if isinstance(instance, list):
        _validate_array(instance, schema, root, path)
    if isinstance(instance, str):
        _validate_string(instance, schema, path)
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        _validate_number(instance, schema, path)
    for sub in schema.get("allOf", []) if isinstance(schema.get("allOf"), list) else []:
        _validate(instance, sub, root, path)
    options = schema.get("anyOf")
    if isinstance(options, list) and options:
        _require_any(instance, options, root, path, "anyOf")
    options = schema.get("oneOf")
    if isinstance(options, list) and options:
        matches = 0
        for sub in options:
            try:
                _validate(instance, sub, root, path)
                matches += 1
            except SchemaValidationError:
                pass
        if matches != 1:
            raise SchemaValidationError(f"oneOf matched {matches} schemas, want 1", path)
    negated = schema.get("not")
    if negated is not None:
        try:
            _validate(instance, negated, root, path)
        except SchemaValidationError:
            pass
        else:
            raise SchemaValidationError("must not match the 'not' schema", path)


def _require_any(
    instance: Any, options: list[Any], root: dict[str, Any], path: str, kw: str
) -> None:
    first_error: SchemaValidationError | None = None
    for sub in options:
        try:
            _validate(instance, sub, root, path)
            return
        except SchemaValidationError as exc:
            if first_error is None:
                first_error = exc
    raise SchemaValidationError(f"{kw} unmatched ({first_error})", path)


def _validate_object(
    instance: dict[str, Any], schema: dict[str, Any], root: dict[str, Any], path: str
) -> None:
    for key in schema.get("required", []) if isinstance(schema.get("required"), list) else []:
        if key not in instance:
            raise SchemaValidationError(f"missing required property {key!r}", path)
    properties = schema.get("properties")
    props: dict[str, Any] = properties if isinstance(properties, dict) else {}
    for key, value in instance.items():
        child = f"{path}.{key}"
        if key in props:
            _validate(value, props[key], root, child)
            continue
        extra = schema.get("additionalProperties", True)
        if extra is False:
            raise SchemaValidationError(f"additional property {key!r} not allowed", path)
        if isinstance(extra, dict):
            _validate(value, extra, root, child)


def _validate_array(
    instance: list[Any], schema: dict[str, Any], root: dict[str, Any], path: str
) -> None:
    min_items = schema.get("minItems")
    if isinstance(min_items, int) and len(instance) < min_items:
        raise SchemaValidationError(f"array shorter than minItems {min_items}", path)
    max_items = schema.get("maxItems")
    if isinstance(max_items, int) and len(instance) > max_items:
        raise SchemaValidationError(f"array longer than maxItems {max_items}", path)
    items = schema.get("items")
    if items is not None:
        for index, item in enumerate(instance):
            _validate(item, items, root, f"{path}[{index}]")


def _validate_string(instance: str, schema: dict[str, Any], path: str) -> None:
    min_length = schema.get("minLength")
    if isinstance(min_length, int) and len(instance) < min_length:
        raise SchemaValidationError(f"string shorter than minLength {min_length}", path)
    max_length = schema.get("maxLength")
    if isinstance(max_length, int) and len(instance) > max_length:
        raise SchemaValidationError(f"string longer than maxLength {max_length}", path)
    pattern = schema.get("pattern")
    if isinstance(pattern, str) and not re.search(pattern, instance):
        raise SchemaValidationError(f"string does not match pattern {pattern!r}", path)


def _validate_number(instance: Any, schema: dict[str, Any], path: str) -> None:
    minimum = schema.get("minimum")
    if isinstance(minimum, (int, float)) and instance < minimum:
        raise SchemaValidationError(f"value below minimum {minimum}", path)
    maximum = schema.get("maximum")
    if isinstance(maximum, (int, float)) and instance > maximum:
        raise SchemaValidationError(f"value above maximum {maximum}", path)
    exclusive_min = schema.get("exclusiveMinimum")
    if isinstance(exclusive_min, (int, float)) and instance <= exclusive_min:
        raise SchemaValidationError(f"value must exceed {exclusive_min}", path)
    exclusive_max = schema.get("exclusiveMaximum")
    if isinstance(exclusive_max, (int, float)) and instance >= exclusive_max:
        raise SchemaValidationError(f"value must be below {exclusive_max}", path)


def validate_against_schema(instance: Any, schema: dict[str, Any]) -> None:
    """Validate ``instance`` against ``schema`` or raise SchemaValidationError."""
    _validate(instance, schema, schema, "$")


# ---------------------------------------------------------------------------
# Server-side header hygiene / Origin / parity guards
# ---------------------------------------------------------------------------


def validate_header_value(name: str, value: str) -> None:
    """Reject CR/LF control characters in a header value."""
    try:
        assert_header_safe(name, value)
    except ValueError as exc:
        raise HeaderHygieneError(str(exc)) from exc


class OriginGuard:
    """Strict Origin validation (spec Security & Endpoint rule 1).

    Absent Origin (non-browser client) is allowed. A present Origin must be
    http(s) with a host that is allowlisted or loopback (when enabled).
    """

    def __init__(
        self,
        allowed_hosts: Any = None,
        *,
        allow_loopback: bool = True,
    ) -> None:
        self.allowed_hosts = frozenset(h.lower() for h in (allowed_hosts or ()))
        self.allow_loopback = allow_loopback

    def check(self, origin: str | None) -> None:
        """Raise OriginForbiddenError (HTTP 403) for an invalid Origin."""
        if origin is None or origin == "":
            return
        validate_header_value("Origin", origin)
        parsed = urlparse(origin)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in ("http", "https") or not host:
            raise OriginForbiddenError(origin)
        if host in self.allowed_hosts:
            return
        if self.allow_loopback and host in _LOOPBACK_HOSTS:
            return
        raise OriginForbiddenError(origin)


def validate_header_parity(headers: Any, body: Any) -> None:
    """Header-to-body parity (spec Server Validation); raises -32020.

    Verifies MCP-Protocol-Version vs ``params._meta`` protocolVersion,
    Mcp-Method vs body ``method``, and (for tools/call, prompts/get,
    resources/read) Mcp-Name vs ``params.name``/``params.uri`` after
    Base64-sentinel decoding. Header names are case-insensitive.
    """
    if not isinstance(body, dict):
        raise HeaderMismatchError("request body must be a JSON object")
    lowered: dict[str, str] = {}
    for key, value in dict(headers).items():
        text_key = str(key).lower()
        text_value = str(value)
        validate_header_value(text_key, text_value)
        lowered[text_key] = text_value

    def require(header: str) -> str:
        value = lowered.get(header)
        if value is None:
            raise HeaderMismatchError(f"missing required header {header}")
        return value

    method = body.get("method")
    if not isinstance(method, str) or not method:
        raise HeaderMismatchError("missing or invalid JSON-RPC method")
    raw_params = body.get("params")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}
    raw_meta = params.get("_meta")
    meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
    version_header = require("mcp-protocol-version")
    if version_header != meta.get(META_PROTOCOL_VERSION):
        raise HeaderMismatchError(
            f"MCP-Protocol-Version header does not match {META_PROTOCOL_VERSION} in body _meta"
        )
    if require("mcp-method") != method:
        raise HeaderMismatchError("Mcp-Method header does not match body method")
    if method in _NAME_REQUIRED_METHODS:
        source = mcp_name_for(method, params)
        if source is None:
            raise HeaderMismatchError(f"body missing name/uri for {method}")
        if decode_header_value(require("mcp-name")) != source:
            raise HeaderMismatchError("Mcp-Name header does not match body name/uri")


# ---------------------------------------------------------------------------
# Client-side tool router
# ---------------------------------------------------------------------------


class McpToolBackend(Protocol):
    """Structural backend contract (McpRegistryClient satisfies it)."""

    async def list_tools(self) -> list[ToolDefinition]: ...

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
    ) -> ToolCallResult: ...


@dataclass(slots=True)
class _SessionState:
    turn_calls: int = 0
    signatures: dict[str, int] = field(default_factory=dict)
    allowlist: frozenset[str] | None = None
    touched_at: float = 0.0


class ToolRouter:
    """Intercept model tool calls; validate, cap, bound loops, then dispatch.

    Per-session state (counters, signatures, allowlists) lives in a bounded
    LRU store: at most ``max_sessions`` sessions, optionally TTL-expired.
    An identical tool+arguments signature dispatched ``loop_threshold``
    times within one turn aborts the next identical call pre-dispatch.
    """

    def __init__(
        self,
        backend: McpToolBackend,
        *,
        default_timeout_s: float = 10.0,
        tool_timeouts: dict[str, float] | None = None,
        max_calls_per_turn: int = 10,
        loop_threshold: int = 3,
        max_sessions: int = 1024,
        session_ttl_s: float | None = None,
        clock: Any = None,
    ) -> None:
        self._backend = backend
        self._default_timeout_s = default_timeout_s
        self._tool_timeouts = dict(tool_timeouts or {})
        self._max_calls_per_turn = max_calls_per_turn
        self._loop_threshold = max(1, loop_threshold)
        self._max_sessions = max(1, max_sessions)
        self._session_ttl_s = session_ttl_s
        self._clock = clock if clock is not None else time.monotonic
        self._sessions: OrderedDict[str, _SessionState] = OrderedDict()
        self._tools: dict[str, ToolDefinition] | None = None

    def _session(self, session_id: str) -> _SessionState:
        now = self._clock()
        state = self._sessions.get(session_id)
        if state is not None and self._session_ttl_s is not None:
            if now - state.touched_at > self._session_ttl_s:
                del self._sessions[session_id]
                state = None
        if state is None:
            state = _SessionState(touched_at=now)
            self._sessions[session_id] = state
            while len(self._sessions) > self._max_sessions:
                self._sessions.popitem(last=False)
        else:
            state.touched_at = now
            self._sessions.move_to_end(session_id)
        return state

    def set_allowlist(self, session_id: str, tools: Any) -> None:
        """Restrict ``session_id`` to ``tools`` (None clears the restriction)."""
        state = self._session(session_id)
        state.allowlist = frozenset(tools) if tools is not None else None

    def begin_turn(self, session_id: str) -> None:
        """Start a new model turn: reset call cap and loop signatures."""
        state = self._session(session_id)
        state.turn_calls = 0
        state.signatures.clear()

    async def refresh_tools(self) -> dict[str, ToolDefinition]:
        """(Re)fetch and cache tool definitions from the backend list."""
        tools = await self._backend.list_tools()
        self._tools = {tool.name: tool for tool in tools}
        return self._tools

    async def _tool(self, name: str) -> ToolDefinition:
        if self._tools is None:
            await self.refresh_tools()
        assert self._tools is not None
        tool = self._tools.get(name)
        if tool is None:
            raise UnknownToolError(f"unknown tool: {name}")
        return tool

    @staticmethod
    def _signature(tool_name: str, arguments: dict[str, Any]) -> str:
        canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=repr)
        return hashlib.sha256(f"{tool_name}:{canonical}".encode()).hexdigest()

    async def call(
        self,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
    ) -> ToolCallResult:
        """Validate and dispatch one tool call; MRTR results pass through."""
        validate_header_value("Mcp-Name", tool_name)
        args: dict[str, Any] = arguments or {}
        state = self._session(session_id)
        if state.allowlist is not None and tool_name not in state.allowlist:
            raise ToolNotAllowedError(f"tool {tool_name!r} not allowed for session")
        tool = await self._tool(tool_name)
        validate_against_schema(args, tool.input_schema)
        signature = self._signature(tool_name, args)
        if state.signatures.get(signature, 0) >= self._loop_threshold:
            raise LoopDetectedError(
                f"identical {tool_name!r} call repeated {self._loop_threshold}x in one turn"
            )
        if state.turn_calls >= self._max_calls_per_turn:
            raise MaxToolCallsExceededError(
                f"session exceeded {self._max_calls_per_turn} tool calls this turn"
            )
        state.signatures[signature] = state.signatures.get(signature, 0) + 1
        state.turn_calls += 1
        timeout = self._tool_timeouts.get(tool_name, self._default_timeout_s)
        try:
            return await asyncio.wait_for(
                self._backend.call_tool(
                    tool_name,
                    args,
                    input_responses=input_responses,
                    request_state=request_state,
                ),
                timeout=timeout,
            )
        except TimeoutError as exc:
            raise ToolTimeoutError(f"tool {tool_name!r} timed out after {timeout}s") from exc

    def session_count(self) -> int:
        """Number of live session states (bounded by ``max_sessions``)."""
        return len(self._sessions)
