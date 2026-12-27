import asyncio

from openstack.connection import Connection

from router_distribution import _log
from router_distribution.agent_inventory import AgentInventory
from router_distribution.exceptions import (
    AgentInventoryError,
    DistributionIncomplete,
    InvalidAgentError,
    RouterException,
    RouterNotFound,
)
from router_distribution.planner import plan_distribution
from router_distribution.router_migrator import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    DEFAULT_POLL_TIMEOUT_SECONDS,
    DEFAULT_SETTLE_TIME_SECONDS,
    RouterMigrator,
)
from router_distribution.utils import get_router_usage

#: Default number of failed migrations that stops the distribution.
DEFAULT_MAX_FAILURES = 3
#: Default number of routers migrated at the same time.
DEFAULT_PARALLEL_MIGRATIONS = 1


class RouterDistribution:
    """The purpose of this class it to perform the distribution of the router based on their usages
    and the max usage limitation set on each agent in order to have Openstack routers load correctly
    distributed on targeted Openstack L3 agents!
    """

    def __init__(
        self,
        conn: Connection,
        agents_to_distribute: list[str],
        target_active_agents: list[str],
        target_standby_agents: list[str],
        excluded_routers: list[str],
        sleep_timer: int,
        dry_run: bool,
        router_weights: dict[str, float] | None = None,
        poll_interval: int = DEFAULT_POLL_INTERVAL_SECONDS,
        poll_timeout: int = DEFAULT_POLL_TIMEOUT_SECONDS,
        settle_time: int = DEFAULT_SETTLE_TIME_SECONDS,
        max_failures: int = DEFAULT_MAX_FAILURES,
        parallel: int = DEFAULT_PARALLEL_MIGRATIONS,
    ):
        """Prepare the class to contain importants variables to perform the distribution process of the routers.
        it also retrieve the list of routers that will be impacte by the distribution process, and plan where each
        of them will be active.

        Args:
            conn (Connection):  It is the primary interface to the Python Openstack SDK.
                It maintains a context for a connection to a region of a cloud provider.
            agents_to_distribute (list[str]):  Set of Openstack L3 Agent UUID where we will extract and distribute
                all router that are hosted on them (active and standby).
            target_active_agents (list[str]): Set of Openstack L3 Agent UUID
                where the routers will be distributed and active.
            target_standby_agents (list[str]): Set of Openstack L3 Agent UUID
                where the routers will be configured in standby.
            excluded_routers (list[str]): Set of Openstack routers that will be excluded from the destributed
                process.
            sleep_timer (int): Sleep periode after each router migration, before the next one starts (seconds).
            dry_run (bool): At True it only simulate migration. False to really perform it.
            router_weights (dict[str, float], optional): mapping of Openstack router UUID to its usage
                weight, used to plan a fair distribution. Routers not present fall back to the mean of
                the configured weights, or an even 1.0 each if none are configured at all.
            poll_interval (int): Delay between two checks of a router/agent state during a migration (seconds).
            poll_timeout (int): Maximum time to wait for a router/agent state transition during a
                migration (seconds).
            settle_time (int): Time left to the Openstack L3 agents to start/stop keepalived before
                switching the active one (seconds).
            max_failures (int): Number of failed migrations that stops the distribution (0: never stop).
            parallel (int): Number of routers migrated at the same time.

        Raises:
            AgentInventoryError: The inventory can't be built because of an Openstack error.
            InvalidAgentError: One of the Openstack L3 agents doesn't exist, or a target is dead or disabled.
        """

        self._agent_inventory = AgentInventory(conn, router_weights)
        self._agents_to_distribute = list(dict.fromkeys(agents_to_distribute))
        self._conn = conn
        self._dry_run = dry_run
        self._excluded_routers = excluded_routers
        self._failed_routers: dict[str, str] = {}
        self._logger = _log.setup_logging("router_distribution")
        self._max_failures = max_failures
        self._parallel = parallel
        self._router_migrator = RouterMigrator(conn, poll_interval, poll_timeout, settle_time)
        self._router_weights = router_weights or {}
        #: Routers that still have to be migrated, with the agent where they must be active
        self._routers_to_migrate: dict[str, str] = {}
        self._skipped_routers: set[str] = set()
        self._sleep_timer = sleep_timer
        self._stop_reason: str | None = None
        self._target_active_agents = list(dict.fromkeys(target_active_agents))
        self._target_standby_agents = list(dict.fromkeys(target_standby_agents))

        self.check_input()
        self._plan = self._get_plan()

    def request_stop(
        self
    ) -> None:
        """Ask the distribution to stop once the migrations in progress are over."""
        self._stop_reason = "stop requested"

    def check_input(
        self
    ) -> None:
        """Check the Openstack L3 agents and routers given as input before moving anything.

        Raises:
            InvalidAgentError: One of the Openstack L3 agents doesn't exist, or a target is dead or disabled.
        """
        inventory = self._agent_inventory.inventory
        errors = [f"agent {agent} doesn't exist" for agent in dict.fromkeys(
            self._agents_to_distribute + self._target_active_agents + self._target_standby_agents)
            if agent not in inventory]
        errors += [f"target agent {agent} ({inventory[agent].host}) is dead or disabled" for agent in dict.fromkeys(
            self._target_active_agents + self._target_standby_agents)
            if agent in inventory and not inventory[agent].is_usable]
        if errors:
            raise InvalidAgentError(f"Invalid Openstack L3 agents: {', '.join(errors)}")

        for agent in self._target_active_agents:
            if self._target_standby_agents == [agent]:
                self._logger.warning(
                    "Routers active on agent %s will have no standby at all: it's the only standby agent!", agent)
        for router in self._excluded_routers:
            if router not in self._agent_inventory.routers:
                self._logger.warning("Excluded router %s is not a running HA router, is it a typo?", router)

    def _get_plan(
        self
    ) -> dict[str, str]:
        """Choose where each router hosted by the agents to distribute must be active. The excluded routers and the
        ones that can't be moved safely are left as is, only their usage is taken into account.

        Returns:
            dict[str, str]: mapping of Openstack router UUID to the UUID of the L3 agent where it must be active.
        """
        inventory = self._agent_inventory.inventory
        usages = {}
        for router, snapshot in self._agent_inventory.routers.items():
            hosting_agents = {snapshot.active_agent, *snapshot.standby_agents}
            if router in self._excluded_routers or hosting_agents.isdisjoint(self._agents_to_distribute):
                continue
            if snapshot.active_agent is None:
                self._logger.warning(
                    "Router %s is skipped, it doesn't have exactly one alive active agent (%s)",
                    router, snapshot.description)
                self._skipped_routers.add(router)
            else:
                usages[router] = get_router_usage(router, self._router_weights)

        return plan_distribution(usages, self._agent_inventory.routers, {
            agent: sum(usage for router, usage in inventory[agent].active_routers.items() if router not in usages)
            for agent in self._target_active_agents})

    def run_distribution(
        self
    ) -> None:
        """Show the plan, perform it (unless it's a dry-run) then report the routers that need attention.

        Raises:
            DistributionIncomplete: The distribution stopped before the end, or some routers were skipped or
                could not be migrated.
        """
        self._log_title("Here the current state of all your L3 agents:")
        self._logger.info(self._agent_inventory)
        routers_to_migrate = self._prepare_plan()
        self._log_title("Here the expected state of all your L3 agents after the distribution:")
        self._logger.info(self._agent_inventory)

        if not self._dry_run:
            self._routers_to_migrate = routers_to_migrate
            try:
                asyncio.run(self._migrate_routers())
                self._check_result()
            finally:
                self._log_report()

        if self._failed_routers or self._skipped_routers or self._routers_to_migrate:
            raise DistributionIncomplete(
                f"{len(self._failed_routers)} routers failed, {len(self._skipped_routers)} were skipped and "
                f"{len(self._routers_to_migrate)} were not processed (see the logs above)")

    def _log_title(
        self,
        title: str
    ) -> None:
        """Log the title of a step of the distribution."""
        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(title)

    def _prepare_plan(
        self
    ) -> dict[str, str]:
        """Log the plan and apply it on the inventory, to show the expected result.

        Returns:
            dict[str, str]: the part of the plan that needs a change in Openstack.
        """
        self._log_title("Here the plan of the distribution:")
        hosts = {agent: snapshot.host for agent, snapshot in self._agent_inventory.inventory.items()}
        routers_to_migrate = {}
        moves = 0
        for router, agent in self._plan.items():
            snapshot = self._agent_inventory.routers[router]
            standbys = set(self._target_standby_agents) - {agent}
            if snapshot.active_agent == agent and snapshot.standby_agents == standbys:
                continue
            routers_to_migrate[router] = agent
            moves += snapshot.active_agent != agent
            self._logger.info(
                "Router %s (usage: %s): active on %s, standby on %s (now %s)", router,
                get_router_usage(router, self._router_weights), hosts[agent],
                ", ".join(sorted(hosts[standby] for standby in standbys)) or "no agent", snapshot.description)
            self._agent_inventory.move_router(router, agent, self._target_standby_agents)
        self._logger.info(
            "%s routers to distribute: %s will change of active agent, %s only of standby agents and %s are already "
            "correctly placed", len(self._plan), moves, len(routers_to_migrate) - moves,
            len(self._plan) - len(routers_to_migrate))
        return routers_to_migrate

    async def _migrate_routers(
        self
    ) -> None:
        """Migrate the routers according to the plan, some of them at the same time if it was asked for."""
        self._log_title(f"Migrating {len(self._routers_to_migrate)} routers, {self._parallel} at a time:")
        results = await asyncio.gather(
            *(self._migrate_next_routers() for _ in range(self._parallel)), return_exceptions=True)
        if self._routers_to_migrate:
            self._logger.error("The distribution stops before the end: %s", self._stop_reason)
        for error in results:
            if error:
                raise error

    async def _migrate_next_routers(
        self
    ) -> None:
        """Migrate routers one by one, until there is none left or the distribution has to stop."""
        while self._routers_to_migrate and not self._stop_reason:
            router = next(iter(self._routers_to_migrate))
            changed = await self._migrate_router(router, self._routers_to_migrate.pop(router))
            self._logger.info("%s routers are still waiting for their migration", len(self._routers_to_migrate))
            if changed and self._routers_to_migrate:
                await self._sleep()

    async def _migrate_router(
        self,
        router: str,
        agent: str
    ) -> bool:
        """Migrate a router. A failure doesn't stop the distribution, unless there are too many of them: the router
        is reported at the end.

        Args:
            router (str): Openstack router UUID.
            agent (str): UUID of the Openstack L3 agent where the router must be active.

        Returns:
            bool: False if nothing was changed in Openstack.
        """
        try:
            return await self._router_migrator.migrate_router(router, agent, self._target_standby_agents)
        except RouterNotFound as error:
            self._logger.info("%s, it's ignored", error)
            return False
        except RouterException as error:
            self._logger.error("%s", error)
            self._failed_routers[router] = str(error)
            if self._max_failures and len(self._failed_routers) >= self._max_failures:
                self._stop_reason = f"{len(self._failed_routers)} migrations failed, the limit is reached"
            return True
        except BaseException:
            # Bug or abort: the other migrations in progress are not interrupted by a bug
            self._failed_routers[router] = "its migration was aborted"
            self._stop_reason = "a migration was aborted"
            raise

    async def _sleep(
        self
    ) -> None:
        """Throttle between real Openstack migrations, without waiting for no-ops.

        The sleep exists to avoid overloading Openstack L3 agents with concurrent VRRP re-elections, so it's only
        useful right after a migration that actually changed something. A stop request interrupts it.
        """
        for _ in range(self._sleep_timer):
            if self._stop_reason:
                break
            await asyncio.sleep(1)

    def _check_result(
        self
    ) -> None:
        """Compare the plan with the final state according to the Openstack API."""
        try:
            self._agent_inventory = AgentInventory(self._conn, self._router_weights)
        except AgentInventoryError as error:
            self._logger.warning("The final state can't be checked. %s", error)
            return
        self._log_title("Here the final state of all your L3 agents based on Openstack API:")
        self._logger.info(self._agent_inventory)
        for router in self._plan.keys() & self._agent_inventory.routers.keys():
            if (router not in self._failed_routers and router not in self._routers_to_migrate
                    and self._agent_inventory.routers[router].active_agent != self._plan[router]):
                self._failed_routers[router] = f"it's not active on agent {self._plan[router]} at the end"

    def _log_report(
        self
    ) -> None:
        """Log every router that is not where it was expected to be, with its current state."""
        if not (self._failed_routers or self._skipped_routers or self._routers_to_migrate):
            self._log_title("All the routers are correctly placed!")
            return
        self._log_title("Some routers are not where they were expected to be:")
        for router, reason in self._failed_routers.items():
            try:
                self._agent_inventory.refresh_router(router)
            except AgentInventoryError as error:
                self._logger.warning("%s", error)
            snapshot = self._agent_inventory.routers.get(router)
            self._logger.warning(
                "FAILED: router %s (%s). Current state: %s", router, reason,
                snapshot.description if snapshot else "deleted")
        for router in sorted(self._skipped_routers):
            snapshot = self._agent_inventory.routers.get(router)
            self._logger.warning(
                "SKIPPED: router %s. Current state: %s", router, snapshot.description if snapshot else "deleted")
        for router in self._routers_to_migrate:
            self._logger.warning("NOT PROCESSED: router %s", router)
