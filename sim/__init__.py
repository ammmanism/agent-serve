"""Simulator and shadow racing (RFC 006)."""

from sim.core import (
    ManualClock,
    Request,
    SimConfig,
    SimResult,
    SimState,
    Simulator,
    percentile,
    trace_order,
)
from sim.strategies import REGISTRY, register

__all__ = [
    "ManualClock",
    "REGISTRY",
    "Request",
    "SimConfig",
    "SimResult",
    "SimState",
    "Simulator",
    "percentile",
    "register",
    "trace_order",
]
# temporary: diagnose bench-regression gate
