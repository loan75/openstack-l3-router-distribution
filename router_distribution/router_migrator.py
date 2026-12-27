import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable

from keystoneauth1.exceptions import HttpServerError, RetriableConnectionFailure
from openstack.connection import Connection
from openstack.exceptions import HttpException, NotFoundException, raise_from_response
from openstack.network.v2.agent import RouterL3Agent

from router_distribution import _log
from router_distribution.exceptions import (
    OPENSTACK_ERRORS,
    NoActiveAgentFound,
    RouterException,
    RouterMigrationError,
    RouterNotFound,
)
from router_distribution.utils import L3_AGENT_TYPE, describe_agents, get_active_agent

#: Default delay between two checks of a router/agent state (seconds).
DEFAULT_POLL_INTERVAL_SECONDS = 5
#: Default maximum time to wait for a router/agent state transition to complete (seconds).
DEFAULT_POLL_TIMEOUT_SECONDS = 60
#: Default time left to the L3 agents to start/stop keepalived before switching the active one (seconds).
DEFAULT_SETTLE_TIME_SECONDS = 10


def _is_transient(
    error: Exception
) -> bool:
    """Tell if an Openstack API error is worth a retry (API unreachable or server error)."""
    if isinstance(error, HttpException):
        return error.status_code is not None and error.status_code >= 500
    return isinstance(error, (RetriableConnectionFailure, HttpServerError))


class RouterMigrator:
    """Perform migration of Openstack HA routers (active and standby) between Openstack L3 agents.

    A classic (keepalived-based) Openstack HA router has no API to directly pick which L3 agent
    becomes active: that is elected by VRRP between whichever agents currently host the router.
    This class forces a specific outcome by first preparing the desired agent as a standby, then
    reducing the router to this agent and the active one, and only then removing the active one -
    so the desired agent is the sole survivor, is ready, and gets elected active.

    Migrations are coroutines, so that several routers can be migrated at the same time: nearly all the duration of
    a migration is spent waiting for the L3 agents. The API requests themselves are sent one at a time, because
    nothing guarantees that openstacksdk can be used by several threads.
    """

    def __init__(
            self,
            conn: Connection,
            poll_interval: int = DEFAULT_POLL_INTERVAL_SECONDS,
            poll_timeout: int = DEFAULT_POLL_TIMEOUT_SECONDS,
            settle_time: int = DEFAULT_SETTLE_TIME_SECONDS,
    ):
        """Store the conn and polling configuration.

        Args:
            conn (Connection):  It is the primary interface to the Python Openstack SDK.
                It maintains a context for a connection to a region of a cloud provider.
            poll_interval (int): Delay between two checks of a router/agent state (seconds).
            poll_timeout (int): Maximum time to wait for a router/agent state transition to
                complete (seconds). Increase it on clouds where L3 HA convergence is slow.
            settle_time (int): Time left to the L3 agents to start keepalived on the desired agent and
                stop it on the others, right before switching the active one (seconds). Openstack
                doesn't expose these steps, so they can't be polled.
        """
        self._conn = conn
        self._poll_interval = poll_interval
        self._poll_timeout = poll_timeout
        self._settle_time = settle_time
        self._logger = _log.setup_logging("router_distribution")

    @property
    def conn(
        self
    ) -> Connection:
        """Return conn object to interact with openstack

        Returns:
            Connection: It is the primary interface to the Python Openstack SDK.
                It maintains a context for a connection to a region of a cloud provider.
        """
        return self._conn

    async def migrate_router(
        self,
        router: str,
        active_agent: str,
        standby_agents: Iterable[str]
    ) -> bool:
        """Perform the complete migration of a router (active and standby).

        Nothing is written unless the router has exactly one alive active agent and all the agents that
        must host it are usable. If the migration fails later, the router gets back its previous agents.

        Args:
            router (str): Openstack router UUID.
            active_agent (str): Openstack L3 Agent UUID where the router will be migrated as active.
            standby_agents (Iterable[str]): Set of Openstack L3 Agent UUID where the router will be
                migrated as standby (active_agent is ignored if it's part of them).

        Raises:
            NoActiveAgentFound: The router doesn't have exactly one alive active L3 agent. Nothing was changed.
            RouterNotFound: The router doesn't exist anymore.
            RouterMigrationError: The migration failed because of an Openstack error or because a state
                transition did not complete in time.

        Returns:
            bool: True if the placement required an Openstack API write, False if the router was already
                correctly placed (a no-op).
        """
        standbys = set(standby_agents) - {active_agent}
        self._logger.info(
            "Migrating router %s: active on %s, standby on %s", router, active_agent, sorted(standbys))

        try:
            initial = await self._get_hosting_agents(router)
            current_active = self._get_active_agent(router, initial)
            if current_active == active_agent and initial.keys() == {active_agent, *standbys}:
                self._logger.info("Router %s is already correctly placed", router)
                return False
            await self._check_agents({active_agent, *standbys})
        except OPENSTACK_ERRORS as error:
            raise self._get_failure(router, error) from error

        try:
            if current_active != active_agent:
                await self._switch_active(router, initial, current_active, active_agent)
            await self._set_standbys(router, active_agent, standbys)
        except (*OPENSTACK_ERRORS, RouterException) as error:
            failure = self._get_failure(router, error)
            if not isinstance(failure, RouterNotFound):
                await self._restore(router, initial)
            raise failure from error

        self._logger.info(
            "Router %s is now active on %s and standby on %s!", router, active_agent, sorted(standbys))
        return True

    async def _switch_active(
        self,
        router: str,
        hosting_agents: dict[str, RouterL3Agent],
        current_active: str,
        target: str
    ) -> None:
        """Move the active instance of a router, that keeps its current active agent until target is ready.

        Args:
            router (str): Openstack router UUID.
            hosting_agents (dict[str, RouterL3Agent]): L3 agents currently hosting the router.
            current_active (str): UUID of the L3 agent that is currently active.
            target (str): UUID of the L3 agent that must become active.
        """
        others = hosting_agents.keys() - {current_active, target}

        if target not in hosting_agents:
            await self._set_hosted(router, target, True)
        await self._wait_ready(router, {target})

        # VRRP doesn't let us choose between several standbys: target must be the only one left
        await self._remove_standbys(router, hosting_agents, others)

        if others or target not in hosting_agents:
            await asyncio.sleep(self._settle_time)

        # Openstack may have moved the router in the meantime: check again right before the switch
        if not await self._is_ready(router, {target}):
            raise RouterMigrationError(f"agent {target} is not ready anymore")
        active = self._get_active_agent(router, await self._get_hosting_agents(router))
        if active not in (current_active, target):
            raise RouterMigrationError(f"the active instance moved to agent {active} during the migration")

        if active != target:
            await self._set_hosted(router, active, False)

        async def is_active():
            return get_active_agent((await self._get_hosting_agents(router)).values()) == target
        await self._wait(is_active, f"router {router} to be active on agent {target}")

    async def _set_standbys(
        self,
        router: str,
        active_agent: str,
        standbys: set[str]
    ) -> None:
        """Set the standby agents of a router. The new ones are ready before the unwanted ones are removed.

        Args:
            router (str): Openstack router UUID.
            active_agent (str): UUID of the L3 agent that is currently active, it's never removed.
            standbys (set[str]): UUIDs of the L3 agents that must be standby.
        """
        for agent in sorted(standbys - (await self._get_hosting_agents(router)).keys()):
            await self._set_hosted(router, agent, True)
        await self._wait_ready(router, standbys)

        hosting_agents = await self._get_hosting_agents(router)
        active = self._get_active_agent(router, hosting_agents)
        if active != active_agent:
            raise RouterMigrationError(f"the active instance moved to agent {active} during the migration")
        await self._remove_standbys(router, hosting_agents, hosting_agents.keys() - standbys - {active_agent})

    async def _remove_standbys(
        self,
        router: str,
        hosting_agents: dict[str, RouterL3Agent],
        agents: set[str]
    ) -> None:
        """Remove a router from some of the L3 agents hosting it as standby.

        Args:
            router (str): Openstack router UUID.
            hosting_agents (dict[str, RouterL3Agent]): L3 agents currently hosting the router.
            agents (set[str]): UUIDs of the L3 agents to remove the router from.
        """
        for agent in sorted(agents):
            if not hosting_agents[agent].is_alive:
                self._logger.warning(
                    "Agent %s is dead: router %s can't be stopped there. Make sure that its host is really down!",
                    hosting_agents[agent].host, router)
            await self._set_hosted(router, agent, False)

    async def _restore(
        self,
        router: str,
        initial: dict[str, RouterL3Agent]
    ) -> None:
        """Give back to a router the agents it had before a failed migration (best effort).

        An agent added by the migration is only removed if another one is active.

        Args:
            router (str): Openstack router UUID.
            initial (dict[str, RouterL3Agent]): L3 agents that hosted the router before the migration.
        """
        self._logger.warning("Migration of router %s failed: restoring its previous agents", router)
        try:
            hosting_agents = await self._get_hosting_agents(router)
            for agent in sorted(initial.keys() - hosting_agents.keys()):
                if initial[agent].is_alive:
                    await self._set_hosted(router, agent, True)
            active = get_active_agent(hosting_agents.values())
            for agent in sorted(hosting_agents.keys() - initial.keys()):
                if active not in (None, agent):
                    await self._set_hosted(router, agent, False)
        except OPENSTACK_ERRORS as error:
            self._logger.error("Previous agents of router %s could not be restored: %s", router, error)

    def _get_failure(
        self,
        router: str,
        error: Exception
    ) -> RouterException:
        """Build the exception that describes why a migration failed.

        Returns:
            RouterException: RouterNotFound if the router was deleted, else RouterMigrationError.
        """
        try:
            self._conn.network.get_router(router)
        except NotFoundException:
            return RouterNotFound(f"Router {router} doesn't exist anymore")
        except OPENSTACK_ERRORS as check_error:
            self._logger.debug("Can't check if router %s still exists: %s", router, check_error)
        return RouterMigrationError(f"Failed to migrate router {router}: {error}")

    async def _get_hosting_agents(
        self,
        router: str
    ) -> dict[str, RouterL3Agent]:
        """Retrieve the L3 agents hosting a router and its HA state on each of them, by agent UUID."""
        return await self._call(
            lambda: {agent.id: agent for agent in self._conn.network.routers_hosting_l3_agents(router)})

    def _get_active_agent(
        self,
        router: str,
        hosting_agents: dict[str, RouterL3Agent]
    ) -> str:
        """Retrieve the UUID of the active L3 agent of a router.

        Raises:
            NoActiveAgentFound: The router doesn't have exactly one alive active L3 agent.
        """
        active_agent = get_active_agent(hosting_agents.values())
        if active_agent is None:
            raise NoActiveAgentFound(
                f"Router {router} doesn't have exactly one alive active L3 agent "
                f"({describe_agents(hosting_agents.values())})")
        return active_agent

    async def _check_agents(
        self,
        agents: set[str]
    ) -> None:
        """Check that routers can be hosted on some L3 agents.

        Raises:
            RouterMigrationError: At least one of them is dead, disabled or deleted. Nothing was changed.
        """
        usable_agents = await self._call(
            lambda: {agent.id for agent in self._conn.network.agents(agent_type=L3_AGENT_TYPE)
                     if agent.is_alive and agent.is_admin_state_up})
        if unusable_agents := sorted(agents - usable_agents):
            raise RouterMigrationError(f"L3 agents {unusable_agents} are dead, disabled or deleted")

    async def _is_ready(
        self,
        router: str,
        agents: set[str]
    ) -> bool:
        """Tell if a router can fail over on some L3 agents.

        The HA state can't tell it: Openstack reports "standby" as soon as the router is scheduled on an
        agent, long before it's built there. The agent only starts keepalived once the HA port is ACTIVE.
        """
        hosting_agents = await self._get_hosting_agents(router)
        ready_hosts = await self._call(
            lambda: {port.binding_host_id for port in self._conn.network.ports(
                device_id=router, device_owner="network:router_ha_interface") if port.status == "ACTIVE"})
        return all(
            agent in hosting_agents and hosting_agents[agent].is_alive and hosting_agents[agent].host in ready_hosts
            for agent in agents)

    async def _wait_ready(
        self,
        router: str,
        agents: set[str]
    ) -> None:
        """Wait until a router can fail over on some L3 agents."""
        await self._wait(lambda: self._is_ready(router, agents),
                         f"router {router} to be ready on agents {sorted(agents)}")

    async def _set_hosted(
        self,
        router: str,
        agent: str,
        hosted: bool
    ) -> None:
        """Add a router to an L3 agent or remove it. Openstack accepts both twice, so they can be retried.

        openstacksdk has a method for each but they hide the HTTP errors, hence the direct requests.
        """
        self._logger.info("%s router %s %s agent %s", "Adding" if hosted else "Removing", router,
                          "to" if hosted else "from", agent)
        url = f"/agents/{agent}/l3-routers"
        if hosted:
            await self._call(lambda: raise_from_response(self._conn.network.post(url, json={"router_id": router})))
        else:
            await self._call(lambda: raise_from_response(self._conn.network.delete(f"{url}/{router}")))

    async def _call[T](
        self,
        request: Callable[[], T]
    ) -> T:
        """Call the Openstack API, that can be unreachable or failing for up to poll_timeout seconds."""
        deadline = time.monotonic() + self._poll_timeout
        while True:
            try:
                return request()
            except OPENSTACK_ERRORS as error:
                if not _is_transient(error) or time.monotonic() >= deadline:
                    raise
                self._logger.warning("Openstack API error, it will be retried: %s", error)
            await asyncio.sleep(self._poll_interval)

    async def _wait(
        self,
        condition: Callable[[], Awaitable[bool]],
        waiting_for: str
    ) -> None:
        """Wait until a condition is met, for up to poll_timeout seconds."""
        deadline = time.monotonic() + self._poll_timeout
        while not await condition():
            if time.monotonic() >= deadline:
                raise RouterMigrationError(
                    f"timeout of {self._poll_timeout} seconds expired waiting for {waiting_for}")
            await asyncio.sleep(self._poll_interval)
