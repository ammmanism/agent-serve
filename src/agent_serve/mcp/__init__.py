"""Native MCP 2026-07-28 Streamable HTTP layer for agent-serve.

Client: ``McpRegistryClient`` (stateless POST /mcp, discovery, TTL tool
cache, MRTR). Router: ``ToolRouter`` (schema validation, allowlists, loop
breaker, timeouts) plus server-side Origin/header-parity guards.
"""

from .registry import (
    ACCEPT_HEADER,
    HEADER_MISMATCH_CODE,
    PROTOCOL_VERSION,
    DiscoverResult,
    McpError,
    McpHeaderMismatchError,
    McpHttpError,
    McpProtocolError,
    McpRegistryClient,
    ToolCallResult,
    ToolDefinition,
    decode_header_value,
    encode_header_value,
)
from .router import (
    HeaderHygieneError,
    HeaderMismatchError,
    LoopDetectedError,
    MaxToolCallsExceededError,
    OriginForbiddenError,
    OriginGuard,
    SchemaValidationError,
    ToolNotAllowedError,
    ToolRouter,
    ToolRouterError,
    ToolTimeoutError,
    UnknownToolError,
    validate_against_schema,
    validate_header_parity,
    validate_header_value,
)

__all__ = [
    "ACCEPT_HEADER",
    "HEADER_MISMATCH_CODE",
    "PROTOCOL_VERSION",
    "DiscoverResult",
    "HeaderHygieneError",
    "HeaderMismatchError",
    "LoopDetectedError",
    "MaxToolCallsExceededError",
    "McpError",
    "McpHeaderMismatchError",
    "McpHttpError",
    "McpProtocolError",
    "McpRegistryClient",
    "OriginForbiddenError",
    "OriginGuard",
    "SchemaValidationError",
    "ToolCallResult",
    "ToolDefinition",
    "ToolNotAllowedError",
    "ToolRouter",
    "ToolRouterError",
    "ToolTimeoutError",
    "UnknownToolError",
    "decode_header_value",
    "encode_header_value",
    "validate_against_schema",
    "validate_header_parity",
    "validate_header_value",
]
