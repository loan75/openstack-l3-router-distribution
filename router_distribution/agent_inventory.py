from dataclasses import dataclass, field

from openstack.connection import Connection
from openstack.exceptions import NotFoundException

from router_distribution import _log
from router_distribution.exceptions import OPENSTACK_ERRORS, AgentInventoryError
from router_distribution.utils import L3_AGENT_TYPE, describe_agents, get_active_agent, get_router_usage


@dataclass
class L3AgentSnapshot:
    """Snapshot of one Openstack L3 agent and the Openstack routers it hosts.

    Attributes:
        host (str): hostname of the Openstack L3 agent.
        active_routers (dict[str, float]): mapping of router UUID to its usage weight,
            for every router this agent currently hosts as active.
        standby_routers (list[str]): UUIDs of the routers this agent currently hosts as standby.
        usage (float): sum of the usage weight of every active router on this agent.
        is_usable (bool): False if the agent is dead or disabled, routers can't be moved on it then.
        unknown_routers (list[str]): UUIDs of the routers this agent currently hosts in another state,
            e.g. "unknown" when all the agents hosting the router are dead.
    """
    host: str
    active_routers: dict[str, float] = field(default_factory=dict)
    standby_routers: list[str] = field(default_factory=list)
    usage: float = 0.0
    is_usable: bool = True
    unknown_routers: list[str] = field(default_factory=list)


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
        """Build the inventory of every Openstack L3 agent and how Openstack HA routers
        are currently hosted on them. Routers that are administratively down are ignored:
        the agents don't run them.

        Args:
            conn (Connection):  It is the primary interface to the Python Openstack SDK.
                It maintains a context for a connection to a region of a cloud provider.
            router_weights (dict[str, float], optional): mapping of Openstack router UUID
                to its usage weight, used to compute each agent's load. Routers not present
                in the mapping fall back to the mean of the configured weights (see
                :func:`router_distribution.utils.get_router_usage`).

        Raises:
            AgentInventoryError: Building the inventory failed because of an Openstack error.
        """
        self._conn = conn
        self._logger = _log.setup_logging("router_distribution")
        self._router_weights = router_weights or {}
        self._inventory: dict[str, L3AgentSnapshot] = {}
        self._routers: dict[str, str] = {}
        self._unhealthy_routers: set[str] = set()

        try:
            for agent in conn.network.agents(agent_type=L3_AGENT_TYPE):
                self._inventory[agent.id] = L3AgentSnapshot(
                    host=agent.host, is_usable=bool(agent.is_alive and agent.is_admin_state_up))

            # Neutron can't filter on the HA attribute: it refuses the request or ignores the filter
            for router in conn.network.routers():
                if not router.is_ha:
                    continue
                if not router.is_admin_state_up:
                    self._logger.info("Router %s is administratively down, it's ignored", router.id)
                    continue
                self._load_router(router.id)
        except OPENSTACK_ERRORS as error:
            raise AgentInventoryError(
                f"Failed to build the Openstack L3 agent inventory: {error}") from error

        self.sort_inventory()

    def _load_router(
        self,
        router: str
    ) -> None:
        """Load in the inventory where a router is hosted, according to the Openstack API.

        Args:
            router (str): Openstack router UUID. If it doesn't exist anymore it's removed from the inventory.
        """
        try:
            agents = list(self._conn.network.routers_hosting_l3_agents(router))
        except NotFoundException:
            self.remove_router(router)
            return

        self.remove_router(router)
        self._routers[router] = describe_agents(agents)
        if get_active_agent(agents) is None:
            self._unhealthy_routers.add(router)
        for agent in agents:
            # An agent can have been registered since the inventory was built
            snapshot = self._inventory.setdefault(agent.id, L3AgentSnapshot(host=agent.host))
            if agent.ha_state == "active":
                usage = get_router_usage(router, self._router_weights)
                snapshot.active_routers[router] = usage
                snapshot.usage += usage
            elif agent.ha_state == "standby":
                snapshot.standby_routers.append(router)
            else:
                snapshot.unknown_routers.append(router)

    def __str__(
        self
    ):
        return "".join(
            f"On {snapshot.host} ({agent_id}) we got {len(snapshot.active_routers)} active routers "
            f"and {len(snapshot.standby_routers)} standby routers! The usage is {format(snapshot.usage, '.2f')}"
            f"{f' ({len(snapshot.unknown_routers)} routers in unknown state)' if snapshot.unknown_routers else ''}\n"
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

    @property
    def routers(
        self
    ) -> dict[str, str]:
        """Get the Openstack HA routers, with the description of their state when they were last loaded.

        Returns:
            dict[str, str]: mapping of Openstack router UUID to e.g. "node1: active, node2: standby".
        """
        return self._routers

    @property
    def unhealthy_routers(
        self
    ) -> set[str]:
        """Get the Openstack routers that can't be moved safely: they didn't have exactly one alive
        active Openstack L3 agent when they were last loaded.

        Returns:
            set[str]: Openstack router UUIDs.
        """
        return self._unhealthy_routers

    def refresh_router(
        self,
        router: str
    ) -> None:
        """Reload from the Openstack API where a router is hosted, e.g. after a failed migration.

        Args:
            router (str): Openstack router UUID.

        Raises:
            AgentInventoryError: The Openstack API can't be reached, the inventory is left as is.
        """
        try:
            self._load_router(router)
        except OPENSTACK_ERRORS as error:
            raise AgentInventoryError(f"Failed to reload router {router}: {error}") from error

    def remove_router(
        self,
        router: str
    ) -> None:
        """Remove a router from the inventory.

        Args:
            router (str): Openstack router UUID.
        """
        self._routers.pop(router, None)
        self._unhealthy_routers.discard(router)
        for snapshot in self._inventory.values():
            snapshot.usage -= snapshot.active_routers.pop(router, 0)
            for routers in (snapshot.standby_routers, snapshot.unknown_routers):
                if router in routers:
                    routers.remove(router)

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
            is_standby = agent_id in standby_agents and agent_id != active_agent
            if is_standby and router not in snapshot.standby_routers:
                snapshot.standby_routers.append(router)
            elif not is_standby and router in snapshot.standby_routers:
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
