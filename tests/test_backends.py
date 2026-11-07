"""CPU tests for backends module."""

from __future__ import annotations

import pytest
from typing import Protocol

try:
    from agent_serve.backends.base import Backend, BackendStats
except ImportError:
    Backend = None  # type: ignore
    BackendStats = None  # type: ignore


def test_backend_protocol_exists() -> None:
    """Backend Protocol exists with required methods."""
    if Backend is None:
        pytest.skip("Backend not implemented yet")

    # Check Protocol has required methods
    assert hasattr(Backend, 'generate')
    assert hasattr(Backend, 'stats')


def test_backend_protocol_is_protocol() -> None:
    """Backend is a Protocol, not a class."""
    if Backend is None:
        pytest.skip("Backend not implemented yet")

    # Protocol has __protocol_attrs__ in Python 3.8+
    # Use typing.get_protocol_members or check for _is_protocol
    from typing import Protocol
    assert issubclass(Backend, Protocol)


def test_backend_stats_dataclass() -> None:
    """BackendStats is a dataclass with expected fields."""
    if BackendStats is None:
        pytest.skip("BackendStats not implemented yet")

    from dataclasses import is_dataclass
    assert is_dataclass(BackendStats)

    # Check fields exist
    stats = BackendStats(
        prefix_cache_hit_rate=0.0,
        prefix_cache_queries=0,
        requests_waiting=0,
        kv_cache_usage=0.0,
    )
    assert stats.prefix_cache_hit_rate == 0.0
    assert stats.prefix_cache_queries == 0
    assert stats.requests_waiting == 0
    assert stats.kv_cache_usage == 0.0


def test_vllm_backend_exists() -> None:
    """VLLMBackend class exists and implements Backend Protocol."""
    try:
        from agent_serve.backends.vllm import VLLMBackend
    except ImportError:
        pytest.skip("VLLMBackend not implemented yet")

    # Should be constructible with base_url (trailing slash added in __post_init__)
    backend = VLLMBackend("http://localhost:8000")
    assert backend.base_url == "http://localhost:8000/"


if __name__ == "__main__":
    pytest.main([__file__, "-v"])