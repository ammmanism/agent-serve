"""Prefix-affinity sticky routing with bounded-load spillover.

Multi-turn sessions and shared-system-prompt cohorts hash by a normalized
Prefix Key (system prompt + sorted tool schemas + optional session prefix)
so they land on the worker holding the warm KV prefix. A bounded-load walk
(the CHBL scheme frozen in ``agent_serve.consistent_hash`` — mirrored here
with configurable vnodes and health states, that module untouched) spills
to the next under-loaded healthy worker when the primary owner exceeds
``ceil(max_load_factor * total_in_flight / healthy_workers)``.

Session pins live in a bounded LRU+TTL store; in-flight counters are
managed by ``lease``/``release`` so the context-manager ``finally`` path
reclaims the slot on errors and timeouts — counters never drift negative.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from enum import Enum
from typing import Any


class WorkerHealth(Enum):
    """Worker lifecycle: serving, gracefully draining, or out of rotation."""

    HEALTHY = "healthy"
    DRAINING = "draining"
    UNHEALTHY = "unhealthy"


def _canonical(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=repr)


def normalize_prefix_key(
    system_prompt: str,
    tool_schemas: Iterable[Any] = (),
    session_prefix: str | None = None,
) -> str:
    """sha256 over system prompt + sorted tool schemas + session prefix."""
    payload = {
        "system_prompt": system_prompt,
        "tool_schemas": sorted(_canonical(schema) for schema in tool_schemas),
        "session_prefix": session_prefix or "",
    }
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def _hash_key(value: str) -> int:
    return int.from_bytes(hashlib.sha256(value.encode()).digest()[:8], "big")


class SessionAffinityStore:
    """Bounded session->worker pins: LRU capacity + TTL expiry (injectable clock)."""

    def __init__(
        self,
        maxsize: int = 4096,
        ttl_s: float = 1800.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if maxsize <= 0:
            raise ValueError("maxsize must be positive")
        self.maxsize = maxsize
        self.ttl_s = ttl_s
        self._clock = clock if clock is not None else time.monotonic
        self._pins: OrderedDict[str, tuple[str, float]] = OrderedDict()

    def get(self, session_id: str) -> str | None:
        """Pinned worker or None (expired pins are deleted, never served)."""
        entry = self._pins.get(session_id)
        if entry is None:
            return None
        worker, expires_at = entry
        if self._clock() >= expires_at:
            del self._pins[session_id]
            return None
        self._pins.move_to_end(session_id)
        return worker

    def put(self, session_id: str, worker_id: str) -> None:
        """Pin a session, evicting the least-recently-used pin at capacity."""
        self._pins[session_id] = (worker_id, self._clock() + self.ttl_s)
        self._pins.move_to_end(session_id)
        while len(self._pins) > self.maxsize:
            self._pins.popitem(last=False)

    def drop_worker(self, worker_id: str) -> None:
        """Remove every pin pointing at ``worker_id`` (hard failure path)."""
        stale = [sid for sid, (worker, _exp) in self._pins.items() if worker == worker_id]
        for sid in stale:
            del self._pins[sid]

    def __len__(self) -> int:
        return len(self._pins)


class PrefixAffinityRouter:
    """Deterministic ring + bounded-load spillover + session affinity.

    ``pick`` increments the chosen worker's in-flight counter; every pick
    must be balanced by ``release`` (directly or via the ``lease`` context
    manager, whose ``finally`` releases on success, error, and timeout).
    """

    def __init__(
        self,
        worker_ids: Iterable[str],
        *,
        vnodes: int = 128,
        max_load_factor: float = 1.25,
        affinity_store: SessionAffinityStore | None = None,
        clock: Callable[[], float] | None = None,
        session_ttl_s: float = 1800.0,
        max_sessions: int = 4096,
    ) -> None:
        workers = list(worker_ids)
        if not workers:
            raise ValueError("at least one worker is required")
        if len(set(workers)) != len(workers):
            raise ValueError(f"duplicate worker ids: {workers}")
        if vnodes <= 0:
            raise ValueError("vnodes must be positive")
        self.vnodes = vnodes
        self.max_load_factor = max_load_factor
        self._health: dict[str, WorkerHealth] = {w: WorkerHealth.HEALTHY for w in workers}
        self._inflight: dict[str, int] = {w: 0 for w in workers}
        self._clock = clock if clock is not None else time.monotonic
        self.store = affinity_store or SessionAffinityStore(
            maxsize=max_sessions, ttl_s=session_ttl_s, clock=self._clock
        )
        self._ring: list[int] = []
        self._owner: dict[int, str] = {}
        self._rebuild()

    # -- ring -----------------------------------------------------------------

    def _rebuild(self) -> None:
        pairs = [
            (f"{worker}#{replica}", worker)
            for worker in self.healthy_workers()
            for replica in range(self.vnodes)
        ]
        self._ring = sorted(_hash_key(name) for name, _worker in pairs)
        self._owner = {_hash_key(name): worker for name, worker in pairs}

    def healthy_workers(self) -> list[str]:
        """Workers eligible for new assignments, in insertion order."""
        return [w for w, state in self._health.items() if state is WorkerHealth.HEALTHY]

    def health_of(self, worker_id: str) -> WorkerHealth:
        return self._health[worker_id]

    def loads(self) -> dict[str, int]:
        """Snapshot of in-flight counters (never negative)."""
        return dict(self._inflight)

    def inflight(self, worker_id: str) -> int:
        return self._inflight[worker_id]

    # -- membership / health transitions --------------------------------------

    def add_worker(self, worker_id: str) -> None:
        """Join healthy: only keys whose arc the new vnodes claim remap."""
        if worker_id in self._health:
            self._health[worker_id] = WorkerHealth.HEALTHY
        else:
            self._health[worker_id] = WorkerHealth.HEALTHY
            self._inflight[worker_id] = 0
        self._rebuild()

    def drain_worker(self, worker_id: str) -> None:
        """Graceful drain: no new assignments; existing pins finish in place."""
        self._health[worker_id] = WorkerHealth.DRAINING
        self._rebuild()

    def mark_unhealthy(self, worker_id: str) -> None:
        """Hard removal: out of ring and session pins dropped immediately."""
        self._health[worker_id] = WorkerHealth.UNHEALTHY
        self.store.drop_worker(worker_id)
        self._rebuild()

    def mark_healthy(self, worker_id: str) -> None:
        self._health[worker_id] = WorkerHealth.HEALTHY
        self._rebuild()

    # -- accounting -------------------------------------------------------------

    def release(self, worker_id: str) -> None:
        """Return one in-flight slot; the counter floors at zero, never negative."""
        if self._inflight.get(worker_id, 0) > 0:
            self._inflight[worker_id] -= 1

    @contextmanager
    def lease_worker(self, worker_id: str) -> Iterator[str]:
        """Hold one slot on a specific worker; released in ``finally``."""
        self._inflight[worker_id] = self._inflight.get(worker_id, 0) + 1
        try:
            yield worker_id
        finally:
            self.release(worker_id)

    @contextmanager
    def lease(self, prefix_key: str, session_id: str | None = None) -> Iterator[str]:
        """Pick a worker for ``prefix_key`` and hold its slot until exit."""
        worker_id = self.pick(prefix_key, session_id=session_id)
        try:
            yield worker_id
        finally:
            self.release(worker_id)

    # -- routing ----------------------------------------------------------------

    def _primary_and_successors(self, prefix_key: str) -> list[str]:
        if not self._ring:
            return []
        start = bisect_right(self._ring, _hash_key(prefix_key))
        ordered: list[str] = []
        seen: set[str] = set()
        for step in range(len(self._ring)):
            owner = self._owner[self._ring[(start + step) % len(self._ring)]]
            if owner not in seen:
                seen.add(owner)
                ordered.append(owner)
                if len(seen) == len(self.healthy_workers()):
                    break
        return ordered

    def pick(self, prefix_key: str, session_id: str | None = None) -> str:
        """Choose a worker (incrementing its load) for this prefix/session.

        Order: live session pin (healthy or gracefully draining) wins;
        otherwise the ring primary, spilling clockwise to the first worker
        at or under the bounded-load ceiling. Caller must ``release``.
        """
        if session_id is not None:
            pinned = self.store.get(session_id)
            if pinned is not None and self._health.get(pinned) in (
                WorkerHealth.HEALTHY,
                WorkerHealth.DRAINING,
            ):
                self._inflight[pinned] += 1
                return pinned
        candidates = self._primary_and_successors(prefix_key)
        if not candidates:
            raise RuntimeError("no healthy workers available for routing")
        total = sum(self._inflight[w] for w in candidates)
        bound = math.ceil(self.max_load_factor * total / len(candidates))
        chosen = candidates[0]
        for worker in candidates:
            if self._inflight[worker] <= bound:
                chosen = worker
                break
        else:  # every candidate over bound: least-loaded degrades gracefully
            chosen = min(candidates, key=lambda w: self._inflight[w])
        self._inflight[chosen] += 1
        if session_id is not None:
            self.store.put(session_id, chosen)
        return chosen

    def route(self, prefix_key: str, session_id: str | None = None) -> str:
        """Choose without accounting (peek): pin lookup + bounded walk only."""
        if session_id is not None:
            pinned = self.store.get(session_id)
            if pinned is not None and self._health.get(pinned) in (
                WorkerHealth.HEALTHY,
                WorkerHealth.DRAINING,
            ):
                return pinned
        candidates = self._primary_and_successors(prefix_key)
        if not candidates:
            raise RuntimeError("no healthy workers available for routing")
        total = sum(self._inflight[w] for w in candidates)
        bound = math.ceil(self.max_load_factor * total / len(candidates))
        for worker in candidates:
            if self._inflight[worker] <= bound:
                return worker
        return min(candidates, key=lambda w: self._inflight[w])


def affinity_key_for_turn(
    system_prompt: str,
    tool_schemas: Iterable[Any],
    session_prefix: str | None = None,
) -> str:
    """Turn-level convenience wrapper over ``normalize_prefix_key``."""
    return normalize_prefix_key(system_prompt, tool_schemas, session_prefix)
