from dataclasses import dataclass, field

from openstack.connection import Connection
from openstack.exceptions import SDKException

from router_distribution.exceptions import AgentInventoryError, L3AgentUnknownState
from router_distribution.utils import get_router_usage


@dataclass
class L3AgentSnapshot:
    """Snapshot of one Openstack L3 agent and the Openstack routers it hosts.

    Attributes:
        host (str): hostname of the Openstack L3 agent.
        active_routers (dict[str, float]): mapping of router UUID to its usage weight,
            for every router this agent currently hosts as active.
        standby_routers (list[str]): UUIDs of the routers this agent currently hosts as standby.
        usage (float): sum of the usage weight of every active router on this agent.
    """
    host: str
    active_routers: dict[str, float] = field(default_factory=dict)
    standby_routers: list[str] = field(default_factory=list)
    usage: float = 0.0


class AgentInventory:
    """The purpose of this class is to build and maintain an in-memory snapshot of every
    Openstack L3 agent and the Openstack routers they host, so that the distribution
    algorithm can plan moves without re-querying the Openstack API after every decision.
    """

    def __init__(
        self,
        conn: Connection,
        router_weights: dict[str, float] | None = None,
    ):
        """Build the inventory of every Openstack L3 agent and how Openstack routers
        are currently hosted on them.

        Args:
            conn (Connection):  It is the primary interface to the Python Openstack SDK.
                It maintains a context for a connection to a region of a cloud provider.
            router_weights (dict[str, float], optional): mapping of Openstack router UUID
                to its usage weight, used to compute each agent's load. Routers not present
                in the mapping fall back to the mean of the configured weights (see
                :func:`router_distribution.utils.get_router_usage`).

        Raises:
            L3AgentUnknownState: Unknown ha_state on an Openstack L3 agent (it should be either
                active or standby).
            AgentInventoryError: Building the inventory failed because of an Openstack SDK error.
        """
        self._router_weights = router_weights or {}
        self._inventory: dict[str, L3AgentSnapshot] = {}

        try:
            for agent in conn.network.agents(agent_type="l3 agent"):
                self._inventory[agent.id] = L3AgentSnapshot(host=agent.host)

            for router in conn.network.routers(is_ha=True):
                for agent in conn.network.routers_hosting_l3_agents(router):
                    snapshot = self._inventory[agent.id]
                    if agent.ha_state == "active":
                        usage = get_router_usage(router.id, self._router_weights)
                        snapshot.active_routers[router.id] = usage
                        snapshot.usage += usage
                    elif agent.ha_state == "standby":
                        snapshot.standby_routers.append(router.id)
                    else:
                        raise L3AgentUnknownState(
                            f"Unknown status {agent.ha_state} on agent {agent.id}!")
        except SDKException as error:
            raise AgentInventoryError(
                f"Failed to build the Openstack L3 agent inventory: {error}") from error

        self.sort_inventory()

    def __str__(
        self
    ):
        return "".join(
            f"On {snapshot.host} ({agent_id}) we got {len(snapshot.active_routers)} active routers "
            f"and {len(snapshot.standby_routers)} standby routers! The usage is {format(snapshot.usage, '.2f')}\n"
            for agent_id, snapshot in sorted(self._inventory.items(), key=lambda item: item[1].host))

    @property
    def inventory(
        self
    ) -> dict[str, L3AgentSnapshot]:
        """Get the inventory of every Openstack L3 agent and the Openstack routers it hosts.

        Returns:
            dict[str, L3AgentSnapshot]: mapping of Openstack L3 agent UUID to its snapshot.
        """
        return self._inventory

    def move_router(
        self,
        router: str,
        active_agent: str,
        standby_agents: list[str]
    ) -> None:
        """Reconfigure router to be active and standby on specific Openstack L3 agent.

        Args:
            router (str): Openstack router that pass traffic between layer-3 networks.
            active_agent (str): Openstack L3 agent UUID.
            standby_agents (list[str]): Set of Openstack L3 agent UUID.
        """
        self.move_active_router(router, active_agent)
        self.move_standby_router(router, active_agent, standby_agents)

    def move_active_router(
        self,
        router: str,
        active_agent: str
    ) -> None:
        """Move an active Openstack router in the inventory to another Openstack L3 agent.

        Args:
            router (str): Openstack router that pass traffic between layer-3 networks.
            active_agent (str): Openstack L3 agent UUID.
        """
        for agent_id, snapshot in self._inventory.items():
            if agent_id == active_agent and router not in snapshot.active_routers:
                usage = get_router_usage(router, self._router_weights)
                snapshot.active_routers[router] = usage
                snapshot.usage += usage
            elif agent_id != active_agent and router in snapshot.active_routers:
                snapshot.active_routers.pop(router)
                snapshot.usage -= get_router_usage(router, self._router_weights)

    def move_standby_router(
        self,
        router: str,
        active_agent: str,
        standby_agents: list[str]
    ) -> None:
        """Move all standby Openstack router in the inventory to one or multiples Openstack L3 agents.

        Args:
            router (str): Openstack router that pass traffic between layer-3 networks.
            active_agent (str): Openstack L3 agent UUID where the Openstack router is currently active.
            standby_agents (list[str]): Set of Openstack L3 agent UUID.
        """
        for agent_id, snapshot in self._inventory.items():
            if agent_id != active_agent and agent_id in standby_agents and router not in snapshot.standby_routers:
                snapshot.standby_routers.append(router)
            elif agent_id not in standby_agents and router in snapshot.standby_routers:
                snapshot.standby_routers.remove(router)

    def sort_inventory(
        self,
        reverse: bool = False
    ) -> None:
        """Sort the active_routers of each agent by usage.
        The purpose of this sort is then to choose how the algo will perform the migration.
        Default behavior is to sort active_routers on ascending order base of the load in order migrate less routers
        (but it mean that routers with a lot of load are more likely to migrate).
        On the other hand, if we force to sort in descending, then routers with heavy load are less likely to migrate.

        Args:
            reverse (bool, optional): If set to True, then the list elements are sorted
            as if each comparison were reversed. Defaults to False.
        """
        for snapshot in self._inventory.values():
            snapshot.active_routers = dict(
                sorted(snapshot.active_routers.items(), key=lambda item: item[1], reverse=reverse))
