"""vLLM OpenAI-compatible backend implementation (RFC 004).

Posts to /v1/chat/completions with stream=False.
Scrapes /metrics for cache stats.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any

import aiohttp

from agent_serve.backends.base import Backend, BackendStats


@dataclass
class VLLMBackend:
    """OpenAI-compatible vLLM backend.

    Posts to /v1/chat/completions with stream=False.
    Scrapes /metrics for cache statistics.
    """

    base_url: str
    _session: aiohttp.ClientSession | None = None

    def __post_init__(self) -> None:
        if not self.base_url.endswith("/"):
            self.base_url += "/"

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(total=60)
            self._session = aiohttp.ClientSession(timeout=timeout)
        return self._session

    async def generate(self, request: dict) -> dict:
        """Generate completion via vLLM's OpenAI-compatible API.

        Args:
            request: OpenAI-compatible request dict.

        Returns:
            OpenAI-compatible response dict.
        """
        session = await self._get_session()
        url = f"{self.base_url}v1/chat/completions"

        # Ensure stream=False for first pass
        payload = {**request, "stream": False}

        async with session.post(url, json=payload) as resp:
            resp.raise_for_status()
            return await resp.json()

    def stats(self) -> BackendStats:
        """Scrape /metrics and extract cache statistics.

        Returns:
            BackendStats with current cache metrics.
        """
        # This is sync because it's called from the exporter's sync context
        # In practice, the exporter runs in a thread pool
        import requests

        try:
            resp = requests.get(f"{self.base_url}metrics", timeout=5)
            resp.raise_for_status()
            return self._parse_metrics(resp.text)
        except Exception:
            # Return zeros on failure
            return BackendStats(
                prefix_cache_hit_rate=0.0,
                prefix_cache_queries=0,
                requests_waiting=0,
                kv_cache_usage=0.0,
            )

    def _parse_metrics(self, metrics_text: str) -> BackendStats:
        """Parse vLLM /metrics text format.

        Expected metrics:
        - gpu_prefix_cache_hit_rate (gauge)
        - gpu_prefix_cache_queries (counter)
        - num_requests_waiting (gauge)
        - kv_cache_usage_perc (gauge)
        """
        hit_rate = 0.0
        queries = 0
        waiting = 0
        kv_usage = 0.0

        for line in metrics_text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue

            # Parse: metric_name value
            parts = line.split()
            if len(parts) < 2:
                continue

            name = parts[0]
            try:
                value = float(parts[1])
            except ValueError:
                continue

            if "prefix_cache_hit_rate" in name:
                hit_rate = value
            elif "prefix_cache_queries" in name or "prefix_cache_total" in name:
                queries = int(value)
            elif "requests_waiting" in name or "num_requests_waiting" in name:
                waiting = int(value)
            elif "kv_cache_usage" in name:
                kv_usage = value / 100.0 if value > 1.0 else value

        return BackendStats(
            prefix_cache_hit_rate=hit_rate,
            prefix_cache_queries=queries,
            requests_waiting=waiting,
            kv_cache_usage=kv_usage,
        )

    async def close(self) -> None:
        """Close the HTTP session."""
        if self._session and not self._session.closed:
            await self._session.close()