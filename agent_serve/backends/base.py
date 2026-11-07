"""Backend Protocol (RFC 004).

One Protocol, not a class hierarchy. The interface is the contract;
the implementations are interchangeable.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class Backend(Protocol):
    """Backend interface for LLM generation.

    One Protocol, not a class hierarchy. The interface is the contract;
    the implementations are interchangeable.
    """

    base_url: str

    async def generate(self, request: dict) -> dict:
        """Generate completion for the given request.

        Args:
            request: OpenAI-compatible request dict with keys:
                - model: str
                - messages: list[dict]
                - max_tokens: int
                - temperature: float
                - stream: bool

        Returns:
            OpenAI-compatible response dict with keys:
                - choices: list[dict]
                - usage: dict
        """
        ...

    def stats(self) -> BackendStats:
        """Return current backend statistics.

        Returns:
            BackendStats with current metrics.
        """
        ...


@dataclass(frozen=True)
class BackendStats:
    """Backend statistics from /metrics scrape.

    Attributes:
        prefix_cache_hit_rate: Hit rate as float 0.0..1.0
        prefix_cache_queries: Total prefix cache queries (counter)
        requests_waiting: Number of requests waiting in queue (gauge)
        kv_cache_usage: KV cache usage as float 0.0..1.0 (gauge)
    """

    prefix_cache_hit_rate: float
    prefix_cache_queries: int
    requests_waiting: int
    kv_cache_usage: float
