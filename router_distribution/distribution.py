import time

from openstack.connection import Connection

from router_distribution import _log
from router_distribution.agent_inventory import AgentInventory
from router_distribution.exceptions import NoTargetEvacuationFound
from router_distribution.openstack_router import OpenstackRouter
from router_distribution.utils import get_router_usage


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
        dry_run: bool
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
        """

        self._agent_inventory = AgentInventory(conn)
        self._agents_to_distribute = agents_to_distribute
        self._conn = conn
        self._excluded_routers = excluded_routers
        self._logger = _log.setup_logging("router_distribution")
        self._openstack_router = OpenstackRouter(conn, dry_run)
        self._routers_to_distribute = {}
        self._sleep_timer = sleep_timer
        self._target_active_agents = target_active_agents
        self._target_usage_per_agent = 0
        self._target_standby_agents = target_standby_agents

        self.fill_router_to_distribute()
        self.update_target_usage_per_agent()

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
            self._target_usage_per_agent)
        routers_dict = self._routers_to_distribute.copy()
        for router, usage in routers_dict.items():
            if usage > self._target_usage_per_agent:
                # The router need to be hosted on a dedicated agent.
                # Check if it's already the case!
                for agent_uuid, agent in inventory.items():
                    if (agent_uuid in self._target_active_agents and
                            router in agent['active_routers'].keys() and len(agent['active_routers']) == 1):
                        self._logger.info(
                            "Overloaded router %s is already isolated on agent %s!",
                            router, agent['host'])
                        self._openstack_router.openstack_migrate_router(
                            router, agent_uuid, self._target_standby_agents)
                        self._agent_inventory.move_router(
                            router, agent_uuid, self._target_standby_agents)
                        self.pop_routers_to_distribute(router)
                        self.remove_target_active_agent(agent_uuid)
                        time.sleep(self._sleep_timer)
                        break

    def check_correctly_placed_routers(
        self
    ) -> None:
        """Verify if a router is already active on the target. If it's the case we ignore him and only check
        if its standby are correctly configured.
        """
        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "Checking if there is routers that are already correclty placed...")
        for agent_uuid, agent in self._agent_inventory.inventory.items():
            current_usage = 0
            if agent_uuid in self._target_active_agents:
                for router_uuid, router_usage in agent['active_routers'].items():
                    if current_usage + router_usage <= self._target_usage_per_agent:
                        self._logger.info(
                            "No need to move router %s from agent %s!", router_uuid, agent['host'])
                        current_usage += router_usage
                        self._openstack_router.openstack_migrate_standby_router(
                            router_uuid, self._target_standby_agents)
                        self._agent_inventory.move_standby_router(
                            router_uuid, agent_uuid, self._target_standby_agents)
                        self.pop_routers_to_distribute(router_uuid)
                        time.sleep(self._sleep_timer)

    def distribute_leftover_routers(
        self
    ) -> None:
        """In some cases, because the target usage limit on each agent is a mean, we need to exceed
        it in order to distribute the remaining router that need to migrate. In that case we look for
        the least used L3 agent and move the biggest router on it.
        """
        while self._routers_to_distribute:
            least_usage_agent = min(
                self._target_active_agents, key=lambda k: self._agent_inventory.inventory[k]['usage'])

            biggest_usage_router = max(
                self._routers_to_distribute, key=lambda k: self._routers_to_distribute[k])

            self._logger.info(
                "Migrating router %s (usage: %s) on agent %s (current usage: (%s).",
                biggest_usage_router, self._routers_to_distribute[biggest_usage_router], least_usage_agent,
                round(self._agent_inventory.inventory[least_usage_agent]['usage'], 2))
            self._openstack_router.openstack_migrate_router(
                biggest_usage_router, least_usage_agent, self._target_standby_agents)
            self._agent_inventory.move_router(
                biggest_usage_router, least_usage_agent, self._target_standby_agents)
            self.pop_routers_to_distribute(biggest_usage_router)
            time.sleep(self._sleep_timer)

    def evacuate_agent(
        self,
        agent: str,
        excluded_routers: list[str] | None = None,
    ) -> None:
        """Move all active routers out of an Openstack L3 agent (except routers in the list).

        Args:
            agent (str): UUID of an Openstack L3 agent.
            excluded_routers (list[str], optional): list of Openstack router UUID to not move.
        """
        excluded_routers = excluded_routers or []
        routers_to_evacuate = [router for router in
                               self._agent_inventory.inventory[agent]['active_routers'].keys(
                               )
                               if router not in excluded_routers]
        target_agents = set(self._target_active_agents) - {agent}

        self._logger.info(
            "Move all active routers (%s) on other agents (%s)", routers_to_evacuate, target_agents)
        while routers_to_evacuate:
            for agent_uuid in target_agents:
                if not routers_to_evacuate:
                    break
                router_to_move = routers_to_evacuate.pop()
                self._openstack_router.openstack_migrate_router(
                    router_to_move, agent_uuid, self._target_standby_agents)
                self._agent_inventory.move_router(
                    router_to_move, agent_uuid, self._target_standby_agents)
                time.sleep(self._sleep_timer)

    def fill_agent(
        self
    ) -> bool:
        """Migrate an active router on the first agent that can receive him if
        the agent usage doesn't exceed the limit.

        Returns:
            bool: Return True if a router has been moved.
        """
        for agent_uuid, agent in self._agent_inventory.inventory.items():
            if agent_uuid in self._target_active_agents and agent['usage'] < self._target_usage_per_agent:
                self._logger.info(
                    "There is still space to move agent on %s (current usage: %s, target usage: %s, "
                    "remaining usage: %s)",
                    agent['host'], round(agent['usage'], 2), self._target_usage_per_agent,
                    self._target_usage_per_agent - agent['usage'])
                for router, usage in self._routers_to_distribute.items():
                    self._logger.info(
                        "Router %s have a usage of %s.", router, usage)
                    if agent['usage'] + usage <= self._target_usage_per_agent:
                        self._openstack_router.openstack_migrate_router(
                            router, agent_uuid, self._target_standby_agents)
                        self._agent_inventory.move_router(
                            router, agent_uuid, self._target_standby_agents)
                        self.pop_routers_to_distribute(router)
                        time.sleep(self._sleep_timer)
                        return True
                    else:
                        self._logger.info(
                            "Router %s is too big to move on %s", router, agent['host'])
        return False

    def fill_router_to_distribute(
        self
    ) -> None:
        """This function will fill the list containing Openstack router
        that will bi migrated.
        """
        for agent in self._agents_to_distribute:
            for router in self._conn.network.agent_hosted_routers(agent):
                if router.id not in self._excluded_routers:
                    self._routers_to_distribute[router.id] = get_router_usage(
                        router.id)

    def isolate_overloaded_routers(
        self
    ) -> None:
        """It will check if a router exceed the max usage calculated per Openstack L3 agent.
        If it's the case, we will empty an Openstack L3 agent by migrating out all routers configured
        configured as active on it. Then we will migrate this overloaded router on this Openstack L3
        agent.

        Raises:
            NoTargetEvacuationFound: There is no target active agent available to isolate an overloaded
                router on (they all already host an overloaded router or an excluded router).
        """
        # Check overloaded routers (routers that have traffic that exceed load target par agent)
        inventory = self._agent_inventory.inventory
        self._logger.info(
            "--------------------------------------------------------------")
        self._logger.info(
            "Checking if there is other routers that have load that exceed the "
            "target_usage_per_agent %s and need to be isolated...", self._target_usage_per_agent)

        routers_dict = self._routers_to_distribute.copy()
        for router, usage in routers_dict.items():
            if usage > self._target_usage_per_agent:
                # Need to identify the agent without excluded router that contain least active router,
                # then empty it and move the router on it.
                try:
                    agent_with_few_router = min([i for i in inventory.items(
                    ) if i[0] in self._target_active_agents and
                        not [value for value in self._excluded_routers if value in (
                            i[1]['active_routers'].keys())]],
                        key=lambda item: len(item[1]['active_routers']))[0]
                except ValueError:
                    raise NoTargetEvacuationFound(
                        f"There is no agent available to migrate and isolate the overloaded router {router}! "
                        f"The reason is that all target_active_agent {self._target_active_agents} "
                        f"already contain either an overloaded router or a router that is in the excluded list."
                    )
                self._logger.info(
                    "The router %s have an overload usage. He will be isolated on agent %s!",
                    router, inventory[agent_with_few_router]['host'])
                self.evacuate_agent(agent_with_few_router, [router])
                self._openstack_router.openstack_migrate_router(
                    router, agent_with_few_router, self._target_standby_agents)
                self._agent_inventory.move_router(
                    router, agent_with_few_router, self._target_standby_agents)
                self.pop_routers_to_distribute(router)
                self.remove_target_active_agent(
                    agent_with_few_router)
                time.sleep(self._sleep_timer)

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
            self._target_usage_per_agent)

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
        self._logger.info(AgentInventory(self._conn))

    def update_target_usage_per_agent(
        self
    ) -> None:
        """Update the target usage per agent limitation based on the total usage of not distributed router divided by
        the number of target active Openstack L3 agent (round 2).
        """
        if self._routers_to_distribute and self._target_active_agents:
            self._target_usage_per_agent = round(
                sum(self._routers_to_distribute.values()) /
                len(self._target_active_agents),
                2)
        else:
            self._target_usage_per_agent = 0
