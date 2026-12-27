import math
import time

from openstack.connection import Connection

from router_distribution import _log
from router_distribution.agent_inventory import AgentInventory
from router_distribution.exceptions import (
    AgentInventoryError,
    DistributionIncomplete,
    DistributionStopped,
    InvalidAgentError,
    NoActiveAgentAvailable,
    NoTargetEvacuationFound,
    RouterException,
    RouterNotFound,
)
from router_distribution.router_migrator import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    DEFAULT_POLL_TIMEOUT_SECONDS,
    DEFAULT_SETTLE_TIME_SECONDS,
    RouterMigrator,
)
from router_distribution.utils import get_router_usage

#: Default number of failed migrations that stops the distribution.
DEFAULT_MAX_FAILURES = 3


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
    ):
        """Prepare the class to contain importants variables to perform the distribution process of the routers.
        it also retrieve the list of routers that will be impacte by the distribution process.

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
            sleep_timer (int): Sleep periode between each router migration.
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

        Raises:
            AgentInventoryError: The inventory can't be built because of an Openstack error.
            InvalidAgentError: One of the Openstack L3 agents doesn't exist, or a target is dead or disabled.
        """

        self._router_weights = router_weights or {}
        self._agent_inventory = AgentInventory(conn, self._router_weights)
        self._agents_to_distribute = list(dict.fromkeys(agents_to_distribute))
        self._conn = conn
        self._dry_run = dry_run
        self._excluded_routers = excluded_routers
        self._failed_routers: dict[str, str] = {}
        self._logger = _log.setup_logging("router_distribution")
        self._max_failures = max_failures
        self._migrated_routers: set[str] = set()
        self._router_migrator = RouterMigrator(
            conn, dry_run, poll_interval, poll_timeout, settle_time)
        self._routers_to_distribute = {}
        self._skipped_routers: set[str] = set()
        self._sleep_timer = sleep_timer
        self._stop_requested = False
        self._target_active_agents = list(dict.fromkeys(target_active_agents))
        self._target_usage_per_agent = 0
        self._target_standby_agents = list(dict.fromkeys(target_standby_agents))

        self.check_input()
        self.fill_router_to_distribute()
        self.update_target_usage_per_agent()

    def request_stop(
        self
    ) -> None:
        """Ask the distribution to stop once the migration of the current router is over."""
        self._stop_requested = True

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

    def _fits(
        self,
        usage: float
    ) -> bool:
        """Tell if a usage doesn't exceed the target usage per agent (rounding errors are tolerated)."""
        return usage <= self._target_usage_per_agent or math.isclose(usage, self._target_usage_per_agent)

    def _migrate(
        self,
        router: str,
        agent: str,
        is_final: bool = True
    ) -> bool:
        """Migrate a router and update the inventory. A failure doesn't stop the distribution, unless there
        are too many of them: the router is reported at the end and it's not distributed anymore.

        Args:
            router (str): Openstack router UUID.
            agent (str): UUID of the Openstack L3 agent where the router must be active.
            is_final (bool): False if the router still has to be distributed after this migration.

        Raises:
            DistributionStopped: A stop was requested or there are too many failures.

        Returns:
            bool: True if the router is now correctly placed.
        """
        if self._stop_requested:
            raise DistributionStopped("stop requested")

        try:
            changed = self._router_migrator.migrate_router(
                router, agent, self._target_standby_agents)
        except RouterNotFound as error:
            self._logger.info("%s, it's ignored", error)
            self._agent_inventory.remove_router(router)
            self._routers_to_distribute.pop(router, None)
            return False
        except RouterException as error:
            self._logger.error("%s", error)
            self._failed_routers[router] = str(error)
            self._routers_to_distribute.pop(router, None)
            self._refresh_router(router)
            if self._max_failures and len(self._failed_routers) >= self._max_failures:
                raise DistributionStopped(
                    f"{len(self._failed_routers)} migrations failed, the limit is reached") from error
            self._sleep_if_changed(True)
            return False
        except BaseException:
            self._failed_routers[router] = "its migration was aborted"
            self._routers_to_distribute.pop(router, None)
            raise

        self._agent_inventory.move_router(
            router, agent, self._target_standby_agents)
        if is_final:
            self.pop_routers_to_distribute(router)
            self._migrated_routers.add(router)
        self._sleep_if_changed(changed)
        return True

    def _refresh_router(
        self,
        router: str
    ) -> None:
        """Reload from Openstack where a router is hosted, the inventory is left as is if it's not possible."""
        try:
            self._agent_inventory.refresh_router(router)
        except AgentInventoryError as error:
            self._logger.warning("%s", error)

    def _sleep_if_changed(
        self,
        changed: bool
    ) -> None:
        """Throttle between real Openstack migrations, without waiting for no-ops.

        The sleep exists to avoid overloading Openstack L3 agents with concurrent VRRP
        re-elections, so it's only useful right after a migration that actually performed an
        API call. A router that was already correctly placed needs no throttling, and dry-run
        never touches real infrastructure at all, so neither should pay the wait.
        A stop request interrupts it.

        Args:
            changed (bool): value returned by RouterMigrator.migrate_router.
        """
        if changed and not self._dry_run:
            for _ in range(self._sleep_timer):
                if self._stop_requested:
                    break
                time.sleep(1)

    def check_already_isolated_overloaded_routers(
        self
    ) -> None:
        """It will check if a router that is exceeding the max usage calculated per Openstack L3 agent
        is already correctly isolated on a dedicated Openstack L3 agent.
        """
        inventory = self._agent_inventory.inventory
        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "Checking if there is routers that have load that exceed the "
            "target_usage_per_agent %s and that are already correctly isolated...",
            round(self._target_usage_per_agent, 2))
        routers_dict = self._routers_to_distribute.copy()
        for router, usage in routers_dict.items():
            if not self._fits(usage):
                # The router need to be hosted on a dedicated agent.
                # Check if it's already the case!
                for agent_uuid, agent in inventory.items():
                    if (agent_uuid in self._target_active_agents and
                            router in agent.active_routers and len(agent.active_routers) == 1):
                        self._logger.info(
                            "Overloaded router %s is already isolated on agent %s!",
                            router, agent.host)
                        if self._migrate(router, agent_uuid):
                            self.remove_target_active_agent(agent_uuid)
                        break

    def check_correctly_placed_routers(
        self
    ) -> None:
        """Verify if a router is already active on the target. If it's the case we ignore him and only check
        if its standby are correctly configured. The routers that are not part of the distribution (excluded
        or not hosted by the agents to distribute) are left as is, only their usage is taken into account.
        """
        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "Checking if there is routers that are already correclty placed...")
        for agent_uuid in self._target_active_agents:
            agent = self._agent_inventory.inventory[agent_uuid]
            current_usage = sum(usage for router, usage in agent.active_routers.items()
                                if router not in self._routers_to_distribute)
            for router_uuid, router_usage in list(agent.active_routers.items()):
                if router_uuid in self._routers_to_distribute and self._fits(current_usage + router_usage):
                    self._logger.info(
                        "No need to move router %s from agent %s!", router_uuid, agent.host)
                    current_usage += router_usage
                    self._migrate(router_uuid, agent_uuid)

    def distribute_leftover_routers(
        self
    ) -> None:
        """In some cases, because the target usage limit on each agent is a mean, we need to exceed
        it in order to distribute the remaining router that need to migrate. In that case we look for
        the least used L3 agent and move the biggest router on it.

        Raises:
            NoActiveAgentAvailable: There is no target active Openstack L3 agent left to host the
                remaining routers (they have all been consumed, e.g. by isolating overloaded routers).
        """
        while self._routers_to_distribute:
            if not self._target_active_agents:
                raise NoActiveAgentAvailable(
                    f"There is no target active Openstack L3 agent left to host the remaining "
                    f"routers {list(self._routers_to_distribute)}!")

            least_usage_agent = min(
                self._target_active_agents, key=lambda k: self._agent_inventory.inventory[k].usage)

            biggest_usage_router = max(
                self._routers_to_distribute, key=lambda k: self._routers_to_distribute[k])

            self._logger.info(
                "Migrating router %s (usage: %s) on agent %s (current usage: (%s).",
                biggest_usage_router, self._routers_to_distribute[biggest_usage_router], least_usage_agent,
                round(self._agent_inventory.inventory[least_usage_agent].usage, 2))
            self._migrate(biggest_usage_router, least_usage_agent)

    def evacuate_agent(
        self,
        agent: str,
        excluded_routers: list[str] | None = None,
    ) -> None:
        """Move all active routers out of an Openstack L3 agent (except routers in the list and routers
        that are not part of the distribution).

        Args:
            agent (str): UUID of an Openstack L3 agent.
            excluded_routers (list[str], optional): list of Openstack router UUID to not move.

        Raises:
            NoTargetEvacuationFound: There is no other target active agent to move the routers on.
        """
        excluded_routers = excluded_routers or []
        routers_to_evacuate = [router for router in
                               self._agent_inventory.inventory[agent].active_routers
                               if router in self._routers_to_distribute and router not in excluded_routers]
        target_agents = [target for target in self._target_active_agents if target != agent]

        self._logger.info(
            "Move all active routers (%s) on other agents (%s)", routers_to_evacuate, target_agents)
        if routers_to_evacuate and not target_agents:
            raise NoTargetEvacuationFound(
                f"There is no other target active agent to evacuate the routers of agent {agent}!")
        while routers_to_evacuate:
            for agent_uuid in target_agents:
                if not routers_to_evacuate:
                    break
                self._migrate(routers_to_evacuate.pop(), agent_uuid, is_final=False)

    def fill_agent(
        self
    ) -> bool:
        """Migrate an active router on the first agent that can receive him if
        the agent usage doesn't exceed the limit.

        Returns:
            bool: Return True if a router has been moved (or if its migration failed).
        """
        for agent_uuid, agent in self._agent_inventory.inventory.items():
            if agent_uuid in self._target_active_agents and agent.usage < self._target_usage_per_agent:
                self._logger.info(
                    "There is still space to move agent on %s (current usage: %s, target usage: %s, "
                    "remaining usage: %s)",
                    agent.host, round(agent.usage, 2), round(self._target_usage_per_agent, 2),
                    round(self._target_usage_per_agent - agent.usage, 2))
                for router, usage in self._routers_to_distribute.items():
                    self._logger.info(
                        "Router %s have a usage of %s.", router, usage)
                    if self._fits(agent.usage + usage):
                        self._migrate(router, agent_uuid)
                        return True
                    else:
                        self._logger.info(
                            "Router %s is too big to move on %s", router, agent.host)
        return False

    def fill_router_to_distribute(
        self
    ) -> None:
        """This function will fill the list containing Openstack router
        that will bi migrated. The routers that can't be moved safely are skipped.
        """
        for agent in self._agents_to_distribute:
            snapshot = self._agent_inventory.inventory[agent]
            for router in [*snapshot.active_routers, *snapshot.standby_routers, *snapshot.unknown_routers]:
                if router in self._excluded_routers:
                    continue
                if router in self._agent_inventory.unhealthy_routers:
                    self._skipped_routers.add(router)
                else:
                    self._routers_to_distribute[router] = get_router_usage(
                        router, self._router_weights)

        for router in sorted(self._skipped_routers):
            self._logger.warning(
                "Router %s is skipped, it doesn't have exactly one alive active agent (%s)",
                router, self._agent_inventory.routers[router])

    def isolate_overloaded_routers(
        self
    ) -> None:
        """It will check if a router exceed the max usage calculated per Openstack L3 agent.
        If it's the case, we will empty an Openstack L3 agent by migrating out all routers configured
        configured as active on it. Then we will migrate this overloaded router on this Openstack L3
        agent. If no agent can be emptied, the router is not isolated: it will be distributed like the others.
        """
        # Check overloaded routers (routers that have traffic that exceed load target par agent)
        inventory = self._agent_inventory.inventory
        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "Checking if there is other routers that have load that exceed the "
            "target_usage_per_agent %s and need to be isolated...", round(self._target_usage_per_agent, 2))

        routers_dict = self._routers_to_distribute.copy()
        for router, usage in routers_dict.items():
            # A router can have been removed from the distribution because its evacuation failed
            if router in self._routers_to_distribute and not self._fits(usage):
                # Need to identify the agent that contain least active router and only routers that we
                # can move, then empty it and move the router on it.
                candidates = [agent for agent in self._target_active_agents
                              if inventory[agent].active_routers.keys() <= self._routers_to_distribute.keys()]
                if not candidates or len(self._target_active_agents) == 1:
                    self._logger.warning(
                        "The router %s have an overload usage but he can't be isolated: every target active agent "
                        "is needed or contain routers that are not part of the distribution.", router)
                    continue
                agent_with_few_router = min(
                    candidates, key=lambda agent: len(inventory[agent].active_routers))
                self._logger.info(
                    "The router %s have an overload usage. He will be isolated on agent %s!",
                    router, inventory[agent_with_few_router].host)
                self.evacuate_agent(agent_with_few_router, [router])
                if self._migrate(router, agent_with_few_router):
                    self.remove_target_active_agent(agent_with_few_router)

    def pop_routers_to_distribute(
        self,
        router: str
    ) -> None:
        """Pop a router from the distribute dict when he has been moved.

        Args:
            router (str): Openstack router UUID.
        """
        self._routers_to_distribute.pop(router)

    def remove_target_active_agent(
        self,
        agent: str
    ) -> None:
        """Remove an Openstack L3 agent from the active target list when it's full
        (target load of the agent has been reach).

        Args:
            agent (str): Openstack L3 agent UUID.
        """
        self._target_active_agents.remove(agent)
        self.update_target_usage_per_agent()

    def run_distribution(
        self
    ) -> None:
        """Perform the distribution process then report the routers that need attention.

        Raises:
            DistributionIncomplete: The distribution stopped before the end, or some routers were skipped or
                could not be migrated.
        """
        is_complete = False
        try:
            self._distribute_routers()
            is_complete = True
        except RouterException as error:
            self._logger.error("The distribution stops before the end: %s", error)
        finally:
            self._log_report()

        if not is_complete or self._failed_routers or self._skipped_routers:
            raise DistributionIncomplete(
                f"{len(self._failed_routers)} routers failed, {len(self._skipped_routers)} were skipped and "
                f"{len(self._routers_to_distribute)} were not processed (see the report above)")

    def _log_report(
        self
    ) -> None:
        """Log every router that is not where it was expected to be, with its current state."""
        self._logger.info(
            "--------------------------------------------------------------")
        if not (self._failed_routers or self._skipped_routers or self._routers_to_distribute):
            self._logger.info("All the routers are correctly placed!")
            return
        self._logger.warning("Some routers are not where they were expected to be:")
        for router, reason in self._failed_routers.items():
            self._refresh_router(router)
            self._logger.warning(
                "FAILED: router %s (%s). Current state: %s", router, reason,
                self._agent_inventory.routers.get(router, "deleted"))
        for router in sorted(self._skipped_routers):
            self._logger.warning(
                "SKIPPED: router %s. State before the distribution: %s", router,
                self._agent_inventory.routers[router])
        for router in self._routers_to_distribute:
            self._logger.warning("NOT PROCESSED: router %s", router)

    def _distribute_routers(
        self
    ) -> None:
        """Perform the distribution process.
        Well check if there is overloaded routers, ignore correctly places routers and
        then will distribute the routers based on usage limitation that is dynamically
        caculated (It's migrating Openstack router one by one).
        """
        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info("Here the current state of all your L3 agents:")
        self._logger.info(self._agent_inventory)

        self.check_already_isolated_overloaded_routers()

        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "New inventory after the isolation check:")
        self._logger.info(self._agent_inventory)
        self.isolate_overloaded_routers()

        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "New inventory after the isolation:")
        self._logger.info(self._agent_inventory)

        self.check_correctly_placed_routers()

        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "New inventory after the placement check:")
        self._logger.info(self._agent_inventory)
        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "We will distribute %s routers as active on %s agents (%s)! The load on each agent will be around %s.",
            len(self._routers_to_distribute), len(self._target_active_agents), self._target_active_agents,
            round(self._target_usage_per_agent, 2))

        while self._routers_to_distribute:
            self._logger.info(
                "--------------------------------------------------------------")
            self._logger.error(
                "There is still %s routers to distribute!", len(self._routers_to_distribute))
            # Filling the agent based on the limit of target_usage_per_agent
            move_performed = self.fill_agent()
            if not move_performed:
                self.distribute_leftover_routers()
            self._logger.info(
                "--------------------------------------------------------------")
            self._logger.info(
                "New inventory after the move:")
            self._logger.info(self._agent_inventory)

        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "Here the final state of all your L3 agents based on the inventory:")
        self._logger.info(self._agent_inventory)
        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "And here the final state based on Openstack API (it should match the previous inventory printed):")
        try:
            final_inventory = AgentInventory(self._conn, self._router_weights)
        except AgentInventoryError as error:
            self._logger.warning("%s", error)
            return
        self._logger.info(final_inventory)
        for router in final_inventory.unhealthy_routers & self._migrated_routers:
            self._failed_routers[router] = "it became unhealthy after its migration"

    def update_target_usage_per_agent(
        self
    ) -> None:
        """Update the target usage per agent limitation based on the total usage that the target active
        Openstack L3 agents will have to carry (the routers to distribute and the ones already active on them
        that are not part of the distribution) divided by the number of these agents.
        """
        if self._routers_to_distribute and self._target_active_agents:
            other_routers_usage = sum(
                usage for agent in self._target_active_agents
                for router, usage in self._agent_inventory.inventory[agent].active_routers.items()
                if router not in self._routers_to_distribute)
            self._target_usage_per_agent = (
                sum(self._routers_to_distribute.values()) + other_routers_usage) / len(self._target_active_agents)
        else:
            self._target_usage_per_agent = 0
