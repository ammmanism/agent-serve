"""Frozen snapshot of agent_serve/queueing.py @ 4121e83.

Regenerate via scripts/freeze_nano.py. Do not hand-edit.

One idea: a short queue can be the wrong choice for a long request. Whether a
backend stays cheap over a request's lifetime depends on how close it already
is to saturation, not only on how empty it looks right now.
"""

from __future__ import annotations


def externality(mu: float, lam: float) -> float:
    """Expected queue growth per unit of new service demand (M/M/1 hazard).

    The fourth scorer term that does not fit in nano_router.py. Cited via
    Vesta's framing: the cost of routing to backend B is the increase in
    service demand B will experience, weighted by B's current congestion.
    """
    denominator = mu - lam
    if denominator <= 0.0:
        # lam >= mu: the queue grows without bound, so the marginal request
        # costs unboundedly more here than anywhere still under capacity.
        return float("inf")
    return 1.0 / denominator


def routed_cost(service_demand: float, mu: float, lam: float) -> float:
    """service_demand * externality — demand weighted by current congestion."""
    return service_demand * externality(mu, lam)


if __name__ == "__main__":
    # Backend X superficially wins: shallower queue (2 in flight vs 5). But X
    # runs at lam=9 of mu=10 while Y runs at lam=5 of mu=10. For a LONG
    # request (service_demand=4.0) the congestion weighting dominates and Y
    # is the genuinely cheaper backend despite its deeper queue.
    demand = 4.0  # long request, in relative service units
    cost_x = routed_cost(demand, mu=10.0, lam=9.0)  # shallow queue, near saturation
    cost_y = routed_cost(demand, mu=10.0, lam=5.0)
    print(f"cost X = {cost_x}")
    print(f"cost Y = {cost_y}")
    assert cost_x > cost_y, (cost_x, cost_y)
    print("Short-queue X loses to stable Y for a long request.")
