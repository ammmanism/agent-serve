"""Teaching snapshot — the production queueing core (agent_serve/queueing.py)
lands at P6; nothing in agent_serve imports this file before then.

One idea: a short queue can be the wrong choice for a long request. The
per-request cost model separates two congestion quantities — how long you
wait BEHIND existing work (backlog per service slot) and how expensive each
unit of the request is (per-unit service time) — because demand-weighting
can flip naively-stated orderings.
"""

from __future__ import annotations


def externality(mu: float, lam: float) -> float:
    """M/M/1 expected sojourn time per unit of service demand: W = 1/(mu-lam).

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
    """Expected completion delay for a tagged task of size service_demand.

    (demand + backlog) / wait... precisely: demand per service slot plus the
    backlog per slot, both divided by the service rate. Note the asymmetry
    this exposes: the BACKLOG term (lam * externality) punishes a deep queue
    per REQUEST, while the per-demand term scales with the caller's own
    service time — so which backend wins can depend on request length.
    """
    return (service_demand + lam * externality(mu, lam)) / mu


if __name__ == "__main__":
    # Backend X = quietly-loaded slower engine (mu=12, lam=5, backlog 5/7).
    # Backend Y = deep-queue fast engine (mu=100, lam=90, backlog 9 exactly).
    # Naive backlog-sensitive routing ("least outstanding work") always picks
    # X. The demand-weighted price disagrees at length: a SHORT request pays
    # X's backlog per request and wins there; a LONG request pays per unit of
    # service, X's slow slots dominate, and Y's rate wins despite its depth.
    cost_x_short = routed_cost(0.2, mu=12.0, lam=5.0)
    cost_y_short = routed_cost(0.2, mu=100.0, lam=90.0)
    cost_x_long = routed_cost(4.0, mu=12.0, lam=5.0)
    cost_y_long = routed_cost(4.0, mu=100.0, lam=90.0)
    print(f"short: cost X = {cost_x_short:.4f} vs Y = {cost_y_short:.4f}")
    print(f"long : cost X = {cost_x_long:.4f} vs Y = {cost_y_long:.4f}")
    assert cost_x_short < cost_y_short, (cost_x_short, cost_y_short)
    assert cost_x_long > cost_y_long, (cost_x_long, cost_y_long)
    print("Short-queue X wins for short requests; deep-queue Y wins for long ones.")
