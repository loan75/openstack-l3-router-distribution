from openstack.connection import Connection
from openstack.exceptions import SDKException

from router_distribution.exceptions import AgentInventoryError, L3AgentUnknownState
from router_distribution.utils import get_router_usage


class AgentInventory:
    """The purpose of this class it to create and maintain an inventory of all Openstack L3 agents
    and all the routers that they hosts.
    """

    def __init__(
        self,
        conn: Connection
    ):
        """Prepare the class to contain the inventory of all the Openstack L3 agents and how Openstack routers
        are hosted on them.

        Args:
            conn (Connection):  It is the primary interface to the Python Openstack SDK.
                It maintains a context for a connection to a region of a cloud provider.

        Attributes:
            _inventory (dict): A dict of dict that contain informations about all Openstack L3 agents
                and hosted Openstack routers. Here two examples of an inventory that contain 2 openstack L3 agents.
                On each agent we got 2 active routers and 2 standby router. The first with explanation of each
                variable and the second that contain a real world example with real values:

                dict{
                    'openstack_l3agent_uuid_1': dict{
                        'active_routers': dict{
                            'router_uuid_1':'usage_router_1',
                            'router_uuid_2':'usage_router_2',
                        },
                        'standby_routers': [
                            'router_uuid_3',
                            'router_uuid_4',
                        ],
                        'host': 'openstack_l3agent_hostname_1',
                        'usage': 'sum_active_routers_usage',
                    },
                    'openstack_l3agent_uuid_2': dict{
                        'active_routers': dict{
                            'router_uuid_3':'usage_router_3',
                            'router_uuid_4':'usage_router_4',
                        },
                        'standby_routers': [
                            'router_uuid_1',
                            'router_uuid_2',
                        ],
                        'host': 'openstack_l3agent_hostname_2',
                        'usage': 'sum_active_routers_usage',
                    },
                }


                dict{
                    '407999c8-692e-4923-879a-a610c891ac13': dict{
                        'active_routers': dict{
                            'f8e4ee12-e8c8-4d15-8c2b-70acf9b2d6fb': 10,
                            'e320908a-b48a-456f-b91c-f7f6d0b9d758': 50,
                        },
                        'standby_routers': [
                            '5e15060e-9479-40ce-91b1-f3bc1fde07da',
                            '39363a42-d190-43c7-9858-93881e9b09d1',
                        ],
                        'host': 'network-node-01',
                        'usage': 60,
                    },
                    '3c40d2a0-a93a-41cc-9814-bffce4c4ae59': dict{
                        'active_routers': dict{
                            '5e15060e-9479-40ce-91b1-f3bc1fde07da': 100,
                            '39363a42-d190-43c7-9858-93881e9b09d1': 33,
                        },
                        'standby_routers': [
                            'f8e4ee12-e8c8-4d15-8c2b-70acf9b2d6fb',
                            'e320908a-b48a-456f-b91c-f7f6d0b9d758',
                        ],
                        'host': 'network-node-02',
                        'usage': 133,
                    },
                }

        Raises:
            L3AgentUnknownState: Unknown ha_state on an Openstack L3 agent (it should be either active
                or standby).
            AgentInventoryError: Building the inventory failed because of an Openstack SDK error.
        """
        self._inventory = dict()

        try:
            # Init the inventory dict
            for agent in conn.network.agents(agent_type="l3 agent"):
                self._inventory[agent.id] = {
                    'active_routers': {}, 'standby_routers': [], 'host': agent.host, 'usage': 0}

            # Generate inventory of the actual state of the openstack l3 agents and routers hosted on them
            for router in conn.network.routers(is_ha=True):
                for agent in conn.network.routers_hosting_l3_agents(router):
                    if agent.ha_state == "active":
                        self._inventory[agent.id]['active_routers'][router.id] = get_router_usage(
                            router.id)
                        self._inventory[agent.id]['usage'] += self._inventory[agent.id]['active_routers'][router.id]
                    elif agent.ha_state == "standby":
                        self._inventory[agent.id]['standby_routers'].append(
                            router.id)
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
            f"On {value['host']} ({key}) we got {len(value['active_routers'])} active routers "
            f"and {len(value['standby_routers'])} standby routers! The usage is {format(value['usage'], '.2f')}\n"
            for key, value in sorted(self._inventory.items(), key=lambda k: k[1]['host']))

    @property
    def inventory(
        self
    ) -> dict:
        """Get a inventory that contain informations about all Openstack L3 agents and hosted Openstack routers.

        Returns:
            dict: inventory that contain informations about all Openstack L3 agents and hosted Openstack routers.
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
        for agent_id, agent in self._inventory.items():
            if agent_id == active_agent and router not in agent['active_routers']:
                agent['active_routers'][router] = get_router_usage(
                    router)
                agent['usage'] += agent['active_routers'][router]
            elif agent_id != active_agent and router in agent['active_routers']:
                agent['active_routers'].pop(router)
                agent['usage'] -= get_router_usage(router)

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
        for agent_id, agent in self._inventory.items():
            if agent_id != active_agent and agent_id in standby_agents and router not in agent['standby_routers']:
                agent['standby_routers'].append(router)
            elif agent_id not in standby_agents and router in agent['standby_routers']:
                agent['standby_routers'].remove(router)

    def sort_inventory(
        self,
        reverse: bool = False
    ) -> None:
        """Sort the dictionnary of active_routers on each agent key.
        The purpose of this sort is then to choose how the algo will perform the migration.
        Default behavior is to sort active_routers on ascending order base of the load in order migrate less routers
        (but it mean that routers with a lot of load are more likely to migrate).
        On the other hand, if we force to sort in descending, then routers with heavy load are less likely to migrate.

        Args:
            reverse (bool, optional): If set to True, then the list elements are sorted
            as if each comparison were reversed. Defaults to False.
        """
        for agent in self._inventory.values():
            agent['active_routers'] = dict(
                sorted(agent['active_routers'].items(), key=lambda item: item[1], reverse=reverse))
