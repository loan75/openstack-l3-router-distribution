import math
from collections import Counter

from router_distribution.agent_inventory import RouterSnapshot

#: An agent that exceeds its fair share by less than this ratio is left as is: moving a router briefly cuts its
#: traffic, that's not worth it for a marginal gain.
TOLERANCE = 0.05


def plan_distribution(
    routers: dict[str, float],
    snapshots: dict[str, RouterSnapshot],
    agents_usage: dict[str, float]
) -> dict[str, str]:
    """Choose the active Openstack L3 agent of every router, to balance the usage of these agents with few moves.

    1. A router that exceeds the fair share of an agent by itself gets a dedicated agent.
    2. The routers stay on their active agent, except the ones that this agent has in excess.
    3. The others go, the biggest ones first, to one of their standby agents if it doesn't exceed its fair share
       (it already runs the router, so the move is faster), else to the least used agent.

    Args:
        routers (dict[str, float]): mapping of router UUID to its usage, for every router to place.
        snapshots (dict[str, RouterSnapshot]): where the routers are hosted now, by router UUID.
        agents_usage (dict[str, float]): mapping of L3 agent UUID to the usage of the routers that stay active
            there whatever the plan is, for every L3 agent that can receive active routers (at least one).

    Returns:
        dict[str, str]: mapping of router UUID to the UUID of the L3 agent where it must be active, by descending
            usage. The same input always gives the same plan.
    """
    plan: dict[str, str] = {}
    usage = dict(agents_usage)
    count: Counter[str] = Counter()

    def place(router: str, agent: str) -> None:
        plan[router] = agent
        usage[agent] += routers[router]
        count[agent] += 1

    def unplace(router: str) -> None:
        agent = plan.pop(router)
        usage[agent] -= routers[router]
        count[agent] -= 1

    by_usage = sorted(routers, key=lambda router: (-routers[router], router))

    # Set aside the agents that already have their share, until the other ones can share equally what remains
    agents = list(agents_usage)
    remaining = list(by_usage)
    while True:
        fair_share = math.fsum([*(routers[router] for router in remaining), *(usage[agent] for agent in agents)]
                               ) / len(agents)
        if full_agents := [agent for agent in agents if _exceeds(usage[agent], fair_share)]:
            agents = [agent for agent in agents if agent not in full_agents]
        elif remaining and _exceeds(routers[remaining[0]], fair_share):
            router = remaining.pop(0)
            displaced = Counter(snapshots[other].active_agent for other in remaining)
            agent = min(agents, key=lambda agent: (
                usage[agent], displaced[agent] + (agent != snapshots[router].active_agent),
                agent not in snapshots[router].standby_agents))
            place(router, agent)
            agents.remove(agent)
        else:
            break

    for router in remaining:
        if snapshots[router].active_agent in agents:
            place(router, snapshots[router].active_agent)
    for agent in agents:
        while _exceeds(usage[agent], fair_share * (1 + TOLERANCE)):
            hosted = [router for router in remaining if plan.get(router) == agent]
            # The biggest one that doesn't exceed the excess, else the smallest one
            unplace(next((router for router in hosted if not _exceeds(routers[router], usage[agent] - fair_share)),
                         hosted[-1]))

    leftovers = []
    for router in remaining:
        if router not in plan:
            standbys = [agent for agent in agents if agent in snapshots[router].standby_agents
                        and not _exceeds(usage[agent] + routers[router], fair_share)]
            if standbys:
                place(router, min(standbys, key=lambda agent: (usage[agent], count[agent])))
            else:
                leftovers.append(router)
    for router in leftovers:
        # The usages are rounded so that computation errors can't break a tie
        place(router, min(agents, key=lambda agent: (
            round(usage[agent], 6), agent != snapshots[router].active_agent, count[agent],
            agent not in snapshots[router].standby_agents)))

    return {router: plan[router] for router in by_usage}


def _exceeds(
    usage: float,
    limit: float
) -> bool:
    """Tell if a usage exceeds a limit, computation errors are tolerated."""
    return usage > limit and not math.isclose(usage, limit)
