from openstack.connection import Connection
from openstack.exceptions import SDKException
from waiting import wait
from waiting.exceptions import TimeoutExpired

from router_distribution import _log
from router_distribution.exceptions import NoActiveAgentFound, RouterMigrationError

#: Default delay between two checks of a router/agent state (seconds).
DEFAULT_POLL_INTERVAL_SECONDS = 10
#: Default maximum time to wait for a router/agent state transition to complete (seconds).
DEFAULT_POLL_TIMEOUT_SECONDS = 60


class RouterMigrator:
    """Perform migration of Openstack HA routers (active and standby) between Openstack L3 agents.

    A classic (keepalived-based) Openstack HA router has no API to directly pick which L3 agent
    becomes active: that is elected by VRRP between whichever agents currently host the router.
    This class forces a specific outcome by temporarily reducing the router to a single alive
    agent, adding the desired agent back, and only then removing the previous one - so the
    desired agent is the sole survivor and gets elected active.
    """

    def __init__(
            self,
            conn: Connection,
            dry_run: bool,
            poll_interval: int = DEFAULT_POLL_INTERVAL_SECONDS,
            poll_timeout: int = DEFAULT_POLL_TIMEOUT_SECONDS,
    ):
        """Store the conn, dry_run and polling configuration.

        Args:
            conn (Connection):  It is the primary interface to the Python Openstack SDK.
                It maintains a context for a connection to a region of a cloud provider.
            dry_run (bool): At True it only simulate migration. False to really perform it.
            poll_interval (int): Delay between two checks of a router/agent state (seconds).
            poll_timeout (int): Maximum time to wait for a router/agent state transition to
                complete (seconds). Increase it on clouds where L3 HA convergence is slow.
        """
        self._conn = conn
        self._dry_run = dry_run
        self._poll_interval = poll_interval
        self._poll_timeout = poll_timeout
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

    @property
    def dry_run(
        self
    ) -> bool:
        """Return dry_run boolean.

        Returns:
            bool: At True it only simulate migration. False to really perform it.
        """
        return self._dry_run

    def migrate_router(
        self,
        router: str,
        active_agent: str,
        standby_agents: list[str]
    ) -> None:
        """Perform the complete migration of a router (active and standby).

        Args:
            router (str): Openstack router UUID.
            active_agent (str): Openstack L3 Agent UUID where the routers will be migrated as active.
            standby_agents (list[str]): Set of Openstack L3 Agent UUID where the routers will be migrated
                as standby.

        Raises:
            RouterMigrationError: The migration failed because of an Openstack SDK error or because a state
                transition did not complete in time.
            NoActiveAgentFound: The router currently has no alive active L3 agent.

        Returns:
            bool: True if either the active or the standby placement actually required an Openstack API
                call, False if the router was already fully correctly placed (a no-op).
        """
        active_changed = self.migrate_active_router(router, active_agent)
        standby_changed = self.migrate_standby_router(router, standby_agents)
        return active_changed or standby_changed

    def migrate_active_router(
        self,
        router: str,
        active_agent: str
    ) -> bool:
        """Migrate the active router on a specify Openstack L3 agent.
        At the end of the migration, the router will only have one active agent (all its standby are removed).

        Args:
            router (str): Openstack router UUID.
            active_agent (str): Openstack L3 Agent UUID where the routers will be migrated as active.

        Raises:
            RouterMigrationError: The migration failed because of an Openstack SDK error or because a state
                transition did not complete in time.
            NoActiveAgentFound: The router currently has no alive active L3 agent.

        Returns:
            bool: True if an Openstack API call was actually needed (the router wasn't already active on
                the right agent with no leftover standby), False if it was already correct.
        """
        self._logger.info(
            "Migrating active router %s on agent %s", router, active_agent)

        if self.dry_run:
            self._logger.info(
                "DRYRUN: Router %s is now active on %s!", router, active_agent)
            return True

        try:
            changed = self._perform_migrate_active_router(router, active_agent)
        except (SDKException, TimeoutExpired) as error:
            raise RouterMigrationError(
                f"Failed to migrate active router {router} to agent {active_agent}: {error}") from error

        self._logger.info(
            "Router %s is now active on %s!", router, active_agent)
        return changed

    def _perform_migrate_active_router(
        self,
        router: str,
        active_agent: str
    ) -> bool:
        """Perform the actual SDK calls and state polling for :meth:`migrate_active_router`.

        Returns:
            bool: True if any Openstack API call was actually made.
        """
        openstack_router = self._conn.network.get_router(router)
        changed = False

        for standby_agent in self._conn.network.routers_hosting_l3_agents(openstack_router, ha_state="standby"):
            self._conn.network.remove_router_from_agent(
                standby_agent.id, openstack_router)
            changed = True

        # Wait that the router have only one alive and active l3 agent
        wait(lambda: len([agent for agent in self._conn.network.routers_hosting_l3_agents(openstack_router)
                          if agent.is_alive]) == 1, sleep_seconds=self._poll_interval,
             timeout_seconds=self._poll_timeout,
             waiting_for=f"router {router} to have only one alive and active l3 agent!")

        current_openstack_active_agent = next(
            self._conn.network.routers_hosting_l3_agents(openstack_router, ha_state="active"), None)
        if current_openstack_active_agent is None:
            raise NoActiveAgentFound(
                f"Router {router} currently has no alive active L3 agent!")

        if current_openstack_active_agent.id != active_agent:
            changed = True
            self._conn.network.add_router_to_agent(
                active_agent, openstack_router)

            wait(lambda: len([agent for agent in
                              self._conn.network.routers_hosting_l3_agents(openstack_router,
                                                                           ha_state="standby",
                                                                           id=active_agent)
                              if agent.is_alive]) == 1, sleep_seconds=self._poll_interval,
                 timeout_seconds=self._poll_timeout,
                 waiting_for=f"router {router} to have one standby on agent {active_agent}!")

            # Verify that the router have only be alive one two l3 agents
            wait(lambda: len([agent for agent in
                              self._conn.network.routers_hosting_l3_agents(openstack_router)
                              if agent.is_alive]) == 2, sleep_seconds=self._poll_interval,
                 timeout_seconds=self._poll_timeout,
                 waiting_for=f"router {router} to have one active agent and one standby agent!")

            self._conn.network.remove_router_from_agent(
                current_openstack_active_agent.id, openstack_router)

        wait(lambda: len([agent for agent in
                          self._conn.network.routers_hosting_l3_agents(openstack_router, ha_state="active",
                                                                       id=active_agent)
                          if agent.is_alive]) == 1, sleep_seconds=self._poll_interval,
             timeout_seconds=self._poll_timeout,
             waiting_for=f"router {router} to be active and alive on agent {active_agent}!")

        return changed

    def migrate_standby_router(
        self,
        router: str,
        standby_agents: list[str]
    ) -> bool:
        """Configure the correct standby agent for a router.
        It will set the router in standby on the agent provided in standby_agents list and remove
        all the other that are not part of it (it doesn't remove the agent that is currently active for this router)

        Args:
            router (str): Openstack router UUID.
            standby_agents (list[str]): Set of Openstack L3 Agent UUID where the routers will be migrated
                as standby.

        Raises:
            RouterMigrationError: The migration failed because of an Openstack SDK error or because a state
                transition did not complete in time.
            NoActiveAgentFound: The router currently has no alive active L3 agent.

        Returns:
            bool: True if an Openstack API call was actually needed (the standby set wasn't already
                exactly right), False if it was already correct.
        """
        self._logger.info(
            "Verify and fix standby set on the router %s. All his standby will be %s",
            router, standby_agents)

        if self.dry_run:
            self._logger.info(
                "DRYRUN: Standby on router %s are now correctly set on %s", router, standby_agents)
            return True

        try:
            changed = self._perform_migrate_standby_router(router, standby_agents)
        except (SDKException, TimeoutExpired) as error:
            raise RouterMigrationError(
                f"Failed to migrate standby routers for {router} to agents {standby_agents}: {error}") from error
        return changed

    def _perform_migrate_standby_router(
        self,
        router: str,
        standby_agents: list[str]
    ) -> bool:
        """Perform the actual SDK calls and state polling for :meth:`migrate_standby_router`.

        Returns:
            bool: True if any Openstack API call was actually made.
        """
        openstack_router = self._conn.network.get_router(router)
        openstack_active_agent = next(
            self._conn.network.routers_hosting_l3_agents(openstack_router, ha_state="active"), None)
        if openstack_active_agent is None:
            raise NoActiveAgentFound(
                f"Router {router} currently has no alive active L3 agent!")
        standby_agent_ok = []
        changed = False

        for standby_agent in self._conn.network.routers_hosting_l3_agents(openstack_router, ha_state="standby"):
            if standby_agent.id not in standby_agents:
                self._conn.network.remove_router_from_agent(
                    standby_agent.id, openstack_router)
                changed = True
            else:
                standby_agent_ok.append(standby_agent.id)

        for standby_agent in standby_agents:
            if standby_agent not in standby_agent_ok:
                self._conn.network.add_router_to_agent(
                    standby_agent, openstack_router)
                changed = True

        wait(lambda: len([
            agent for agent in self._conn.network.routers_hosting_l3_agents(openstack_router, ha_state="standby")
            if agent.is_alive]) == len([
                agent for agent in standby_agents if agent != openstack_active_agent.id]),
            sleep_seconds=self._poll_interval, timeout_seconds=self._poll_timeout,
            waiting_for=f"router {router} to have all its standby agents alive")

        wait(lambda: len([agent for agent in self._conn.network.routers_hosting_l3_agents(openstack_router)
                          if not agent.is_alive]) == 0,
             sleep_seconds=self._poll_interval, timeout_seconds=self._poll_timeout,
             waiting_for=f"router {router} to have all its agents alive")

        self._logger.info(
            "Standby on router %s are now correctly set on %s", router,
            [agent.id for agent in
             self._conn.network.routers_hosting_l3_agents(openstack_router, ha_state="standby")])

        return changed
