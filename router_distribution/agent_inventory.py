from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from openstack.connection import Connection
from openstack.exceptions import HttpException, NotFoundException
from openstack.network.v2.agent import RouterL3Agent

from router_distribution import _log
from router_distribution.exceptions import OPENSTACK_ERRORS, AgentInventoryError
from router_distribution.utils import L3_AGENT_TYPE, describe_agents, get_active_agent, get_router_usage

#: Number of routers loaded at the same time. The HA state is only available router by router, hence as many requests.
INVENTORY_WORKERS = 8


@dataclass(frozen=True)
class RouterSnapshot:
    """Snapshot of where one Openstack router is hosted.

    Attributes:
        active_agent (str | None): UUID of its active Openstack L3 agent. None if there isn't exactly one alive
            active agent: the router can't be moved safely then.
        standby_agents (frozenset[str]): UUIDs of the other Openstack L3 agents hosting it.
        description (str): e.g. "node1: active, node2: standby", for the logs.
    """
    active_agent: str | None
    standby_agents: frozenset[str]
    description: str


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
        self._routers: dict[str, RouterSnapshot] = {}

        try:
            for agent in conn.network.agents(agent_type=L3_AGENT_TYPE):
                self._inventory[agent.id] = L3AgentSnapshot(
                    host=agent.host, is_usable=bool(agent.is_alive and agent.is_admin_state_up))

            # Neutron can't filter on the HA attribute: it refuses the request or ignores the filter
            routers = []
            for router in conn.network.routers():
                if not router.is_ha:
                    continue
                if not router.is_admin_state_up:
                    self._logger.info("Router %s is administratively down, it's ignored", router.id)
                    continue
                routers.append(router.id)
            with ThreadPoolExecutor(INVENTORY_WORKERS) as pool:
                for router, agents in zip(routers, pool.map(self._get_hosting_agents, routers), strict=True):
                    self._load_router(router, agents)
        except OPENSTACK_ERRORS as error:
            raise AgentInventoryError(
                f"Failed to build the Openstack L3 agent inventory: {error}") from error

    def _get_hosting_agents(
        self,
        router: str
    ) -> list[RouterL3Agent] | None:
        """Retrieve the L3 agents hosting a router from the Openstack API, or None if it doesn't exist anymore."""
        for is_last_try in (False, True):
            try:
                return list(self._conn.network.routers_hosting_l3_agents(router))
            except NotFoundException:
                return None
            except HttpException as error:
                # When a token is revoked, keystoneauth1 only retries the request of the first thread that notices it
                if is_last_try or error.status_code != 401:
                    raise

    def _load_router(
        self,
        router: str,
        agents: list[RouterL3Agent] | None
    ) -> None:
        """Load in the inventory where a router is hosted.

        Args:
            router (str): Openstack router UUID.
            agents (list[RouterL3Agent] | None): the Openstack L3 agents hosting the router, or None to remove
                it from the inventory.
        """
        self.remove_router(router)
        if agents is None:
            return
        active_agent = get_active_agent(agents)
        self._routers[router] = RouterSnapshot(
            active_agent, frozenset(agent.id for agent in agents) - {active_agent}, describe_agents(agents))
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
    ) -> dict[str, RouterSnapshot]:
        """Get the Openstack HA routers and where they were hosted when they were last loaded.

        Returns:
            dict[str, RouterSnapshot]: mapping of Openstack router UUID to its snapshot.
        """
        return self._routers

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
            self._load_router(router, self._get_hosting_agents(router))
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
        """Reconfigure router to be active and standby on specific Openstack L3 agent. Only the content of the
        agents is updated, to show the expected result of a distribution.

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
