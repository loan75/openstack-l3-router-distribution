from unittest import TestCase, mock

import requests
from fake_neutron import FakeNeutronTestCase

from router_distribution import agent_inventory
from router_distribution.agent_inventory import L3AgentSnapshot, RouterSnapshot
from router_distribution.exceptions import AgentInventoryError


@mock.patch('router_distribution.agent_inventory.Connection')
@mock.patch('router_distribution.agent_inventory.get_router_usage')
class TestInitAgentInventory(TestCase):

    def test_init_inventory(self, usage_mock, connection_mock):

        usage_mock.side_effect = [5, 10, 5, 10, 5, 10, 5, 10, 5]

        agent1_mock = mock.MagicMock()
        agent2_mock = mock.MagicMock()
        agent3_mock = mock.MagicMock()
        agent4_mock = mock.MagicMock()
        agent1_mock.id = "11111111-1111-1111-1111-111111111111"
        agent2_mock.id = "22222222-2222-2222-2222-222222222222"
        agent3_mock.id = "33333333-3333-3333-3333-333333333333"
        agent4_mock.id = "44444444-4444-4444-4444-444444444444"
        agent1_mock.host = "host1"
        agent2_mock.host = "host2"
        agent3_mock.host = "host3"
        agent4_mock.host = "host4"

        agent_list_mock = [agent1_mock, agent2_mock, agent3_mock, agent4_mock]

        router1_mock = mock.MagicMock()
        router2_mock = mock.MagicMock()
        router3_mock = mock.MagicMock()
        router4_mock = mock.MagicMock()
        router5_mock = mock.MagicMock()
        router6_mock = mock.MagicMock()
        router7_mock = mock.MagicMock()
        router8_mock = mock.MagicMock()
        router9_mock = mock.MagicMock()
        router1_mock.id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        router2_mock.id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        router3_mock.id = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        router4_mock.id = "dddddddd-dddd-dddd-dddd-dddddddddddd"
        router5_mock.id = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
        router6_mock.id = "ffffffff-ffff-ffff-ffff-ffffffffffff"
        router7_mock.id = "gggggggg-gggg-gggg-gggg-gggggggggggg"
        router8_mock.id = "hhhhhhhh-hhhh-hhhh-hhhh-hhhhhhhhhhhh"
        router9_mock.id = "iiiiiiii-iiii-iiii-iiii-iiiiiiiiiiii"

        router_list_mock = [router1_mock, router2_mock, router3_mock, router4_mock,
                            router5_mock, router6_mock, router7_mock, router8_mock, router9_mock]

        router_l3_agent_list_mock = []
        for i in range(1, 10):
            router_l3_agent1_mock = mock.MagicMock()
            router_l3_agent2_mock = mock.MagicMock()
            if i % 2 != 0:
                router_l3_agent1_mock.id = "11111111-1111-1111-1111-111111111111"
                router_l3_agent1_mock.host = "host1"
                router_l3_agent2_mock.host = "host2"
                router_l3_agent1_mock.ha_state = "active"
                router_l3_agent2_mock.id = "22222222-2222-2222-2222-222222222222"
                router_l3_agent2_mock.ha_state = "standby"
            else:
                router_l3_agent1_mock.id = "33333333-3333-3333-3333-333333333333"
                router_l3_agent1_mock.host = "host3"
                router_l3_agent2_mock.host = "host4"
                router_l3_agent1_mock.ha_state = "active"
                router_l3_agent2_mock.id = "44444444-4444-4444-4444-444444444444"
                router_l3_agent2_mock.ha_state = "standby"
            router_l3_agent_list_mock.append(
                [router_l3_agent1_mock, router_l3_agent2_mock])

        connection_mock.network.agents.return_value = agent_list_mock
        connection_mock.network.routers.return_value = router_list_mock
        connection_mock.network.routers_hosting_l3_agents.side_effect = dict(
            zip([router.id for router in router_list_mock], router_l3_agent_list_mock, strict=True)).get

        router_weights = {"some": "weights"}
        inventory = agent_inventory.AgentInventory(
            connection_mock, router_weights)

        connection_mock.network.agents.assert_called_once_with(
            agent_type="L3 agent")
        connection_mock.network.routers.assert_called_once_with()

        router_l3_agent_calls = [mock.call(router.id)
                                 for router in router_list_mock]
        connection_mock.network.routers_hosting_l3_agents.assert_has_calls(
            router_l3_agent_calls, any_order=True)
        usage_mock.assert_called_with(router9_mock.id, router_weights)

        target_inventory = {
            agent1_mock.id: L3AgentSnapshot(
                host=agent1_mock.host,
                active_routers={
                    router1_mock.id: 5,
                    router3_mock.id: 5,
                    router5_mock.id: 5,
                    router7_mock.id: 5,
                    router9_mock.id: 5,
                },
                standby_routers=[],
                usage=25,
            ),
            agent2_mock.id: L3AgentSnapshot(
                host=agent2_mock.host,
                active_routers={},
                standby_routers=[
                    router1_mock.id,
                    router3_mock.id,
                    router5_mock.id,
                    router7_mock.id,
                    router9_mock.id,
                ],
                usage=0,
            ),
            agent3_mock.id: L3AgentSnapshot(
                host=agent3_mock.host,
                active_routers={
                    router2_mock.id: 10,
                    router4_mock.id: 10,
                    router6_mock.id: 10,
                    router8_mock.id: 10,
                },
                standby_routers=[],
                usage=40,
            ),
            agent4_mock.id: L3AgentSnapshot(
                host=agent4_mock.host,
                active_routers={},
                standby_routers=[
                    router2_mock.id,
                    router4_mock.id,
                    router6_mock.id,
                    router8_mock.id,
                ],
                usage=0,
            ),
        }

        self.assertEqual(inventory._inventory, target_inventory)

    def test_inventory_str(self, usage_mock, connection_mock):

        usage_mock.return_value = 5
        agent1_mock = mock.MagicMock()
        agent1_mock.id = "11111111-1111-1111-1111-111111111111"
        agent1_mock.host = "host1"
        agent_list_mock = [agent1_mock]

        router1_mock = mock.MagicMock()
        router1_mock.id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        router_list_mock = [router1_mock]

        router_l3_agent1_mock = mock.MagicMock()
        router_l3_agent1_mock.id = "11111111-1111-1111-1111-111111111111"
        router_l3_agent1_mock.ha_state = "active"
        router_l3_agent_list_mock = [router_l3_agent1_mock]

        connection_mock.network.agents.return_value = agent_list_mock
        connection_mock.network.routers.return_value = router_list_mock
        connection_mock.network.routers_hosting_l3_agents.return_value = router_l3_agent_list_mock

        inventory = agent_inventory.AgentInventory(connection_mock)

        expected_str = "".join(
            f"On {
                agent1_mock.host} ({agent1_mock.id}) we got 1 active routers "
            f"and 0 standby routers! The usage is 5.00\n")

        self.assertEqual(str(inventory), expected_str)

    def test_get_inventory(self, _, connection_mock):
        inventory = agent_inventory.AgentInventory(connection_mock)
        self.assertEqual(inventory._inventory, inventory.inventory)

    def test_default_router_weights(self, _, connection_mock):
        inventory = agent_inventory.AgentInventory(connection_mock)
        self.assertEqual(inventory._router_weights, {})


class TestAgentInventoryOperations(TestCase):
    @mock.patch('router_distribution.agent_inventory.Connection')
    @mock.patch('router_distribution.agent_inventory.get_router_usage')
    def setUp(self, usage_mock, connection_mock):

        usage_mock.side_effect = [5, 10, 1, 2, 12, 14, 6, 7, 3]
        agent1_mock = mock.MagicMock()
        agent2_mock = mock.MagicMock()
        agent3_mock = mock.MagicMock()
        agent4_mock = mock.MagicMock()
        agent1_mock.id = "11111111-1111-1111-1111-111111111111"
        agent2_mock.id = "22222222-2222-2222-2222-222222222222"
        agent3_mock.id = "33333333-3333-3333-3333-333333333333"
        agent4_mock.id = "44444444-4444-4444-4444-444444444444"
        agent1_mock.host = "host1"
        agent2_mock.host = "host2"
        agent3_mock.host = "host3"
        agent4_mock.host = "host4"

        agent_list_mock = [agent1_mock, agent2_mock, agent3_mock, agent4_mock]

        router1_mock = mock.MagicMock()
        router2_mock = mock.MagicMock()
        router3_mock = mock.MagicMock()
        router4_mock = mock.MagicMock()
        router5_mock = mock.MagicMock()
        router6_mock = mock.MagicMock()
        router7_mock = mock.MagicMock()
        router8_mock = mock.MagicMock()
        router9_mock = mock.MagicMock()
        router1_mock.id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        router2_mock.id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        router3_mock.id = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        router4_mock.id = "dddddddd-dddd-dddd-dddd-dddddddddddd"
        router5_mock.id = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee"
        router6_mock.id = "ffffffff-ffff-ffff-ffff-ffffffffffff"
        router7_mock.id = "gggggggg-gggg-gggg-gggg-gggggggggggg"
        router8_mock.id = "hhhhhhhh-hhhh-hhhh-hhhh-hhhhhhhhhhhh"
        router9_mock.id = "iiiiiiii-iiii-iiii-iiii-iiiiiiiiiiii"

        router_list_mock = [router1_mock, router2_mock, router3_mock, router4_mock,
                            router5_mock, router6_mock, router7_mock, router8_mock, router9_mock]

        router_l3_agent_list_mock = []
        for i in range(1, 10):
            router_l3_agent1_mock = mock.MagicMock()
            router_l3_agent2_mock = mock.MagicMock()
            if i % 2 != 0:
                router_l3_agent1_mock.id = "11111111-1111-1111-1111-111111111111"
                router_l3_agent1_mock.host = "host1"
                router_l3_agent2_mock.host = "host2"
                router_l3_agent1_mock.ha_state = "active"
                router_l3_agent2_mock.id = "22222222-2222-2222-2222-222222222222"
                router_l3_agent2_mock.ha_state = "standby"
            else:
                router_l3_agent1_mock.id = "33333333-3333-3333-3333-333333333333"
                router_l3_agent1_mock.host = "host3"
                router_l3_agent2_mock.host = "host4"
                router_l3_agent1_mock.ha_state = "active"
                router_l3_agent2_mock.id = "44444444-4444-4444-4444-444444444444"
                router_l3_agent2_mock.ha_state = "standby"
            router_l3_agent_list_mock.append(
                [router_l3_agent1_mock, router_l3_agent2_mock])

        connection_mock.network.agents.return_value = agent_list_mock
        connection_mock.network.routers.return_value = router_list_mock
        connection_mock.network.routers_hosting_l3_agents.side_effect = dict(
            zip([router.id for router in router_list_mock], router_l3_agent_list_mock, strict=True)).get
        self.inventory = agent_inventory.AgentInventory(connection_mock)
        self.target_inventory = {
            agent1_mock.id: L3AgentSnapshot(
                host=agent1_mock.host,
                active_routers={
                    router3_mock.id: 1,
                    router9_mock.id: 3,
                    router1_mock.id: 5,
                    router7_mock.id: 6,
                    router5_mock.id: 12,
                },
                standby_routers=[],
                usage=27,
            ),
            agent2_mock.id: L3AgentSnapshot(
                host=agent2_mock.host,
                active_routers={},
                standby_routers=[
                    router1_mock.id,
                    router3_mock.id,
                    router5_mock.id,
                    router7_mock.id,
                    router9_mock.id,
                ],
                usage=0,
            ),
            agent3_mock.id: L3AgentSnapshot(
                host=agent3_mock.host,
                active_routers={
                    router4_mock.id: 2,
                    router8_mock.id: 7,
                    router2_mock.id: 10,
                    router6_mock.id: 14,
                },
                standby_routers=[],
                usage=33,
            ),
            agent4_mock.id: L3AgentSnapshot(
                host=agent4_mock.host,
                active_routers={},
                standby_routers=[
                    router2_mock.id,
                    router4_mock.id,
                    router6_mock.id,
                    router8_mock.id,
                ],
                usage=0,
            ),
        }

    @mock.patch('router_distribution.agent_inventory.AgentInventory.move_active_router')
    @mock.patch('router_distribution.agent_inventory.AgentInventory.move_standby_router')
    def test_move_router(self, move_standby_mock, move_active_mock):

        router = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        active_agent = "11111111-1111-1111-1111-111111111111"
        standby_agent = ["33333333-3333-3333-3333-333333333333",
                         "44444444-4444-4444-4444-444444444444"]

        self.inventory.move_router(router, active_agent, standby_agent)
        move_active_mock.assert_called_once_with(
            router, active_agent)
        move_standby_mock.assert_called_once_with(
            router, active_agent, standby_agent)

    @mock.patch('router_distribution.agent_inventory.get_router_usage')
    def test_move_active_router(self, usage_mock):

        usage_mock.return_value = 5
        router = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        active_agent = "22222222-2222-2222-2222-222222222222"
        previous_active_agent = "11111111-1111-1111-1111-111111111111"

        self.inventory.move_active_router(router, active_agent)
        usage_mock.assert_called_with(router, self.inventory._router_weights)

        self.target_inventory[previous_active_agent].active_routers.pop(
            router)
        self.target_inventory[previous_active_agent].usage -= usage_mock.return_value
        self.target_inventory[active_agent].active_routers[router] = usage_mock.return_value
        self.target_inventory[active_agent].usage += usage_mock.return_value

        self.assertEqual(self.inventory.inventory, self.target_inventory)

    def test_move_standby_router(self):

        router = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        active_agent = "11111111-1111-1111-1111-111111111111"
        standby_agent = {"33333333-3333-3333-3333-333333333333",
                         "44444444-4444-4444-4444-444444444444"}
        previous_standby_agent = "22222222-2222-2222-2222-222222222222"

        self.inventory.move_standby_router(router, active_agent, standby_agent)

        self.target_inventory[previous_standby_agent].standby_routers.remove(
            router)
        for agent in standby_agent:
            self.target_inventory[agent].standby_routers.append(router)
        self.assertEqual(self.inventory.inventory, self.target_inventory)


class TestAgentInventoryFromNeutron(FakeNeutronTestCase):

    def test_ignored_routers(self):
        self.neutron.add_router(self.az1_n1, ha=False)
        self.neutron.add_router(self.az1_n1, [self.az2_n1], admin_state_up=False)
        router = self.neutron.add_router(self.az1_n1, [self.az2_n1])
        inventory = agent_inventory.AgentInventory(self.conn)
        self.assertEqual(inventory.routers, {router: RouterSnapshot(
            self.az1_n1, frozenset([self.az2_n1]), "az1-n1: active, az2-n1: standby")})
        self.assertEqual(inventory.inventory[self.az1_n1].active_routers, {router: 1})

    def test_unhealthy_routers(self):
        healthy = self.neutron.add_router(self.az2_n1, [self.az1_n1])
        no_active = self.neutron.add_router(None, [self.az2_n1, self.az2_n2])
        lost = self.neutron.add_router(self.az1_n1)
        self.neutron.states[lost, self.az1_n1] = "unknown"
        self.neutron.agents[self.az1_n1]["alive"] = False
        inventory = agent_inventory.AgentInventory(self.conn)
        self.assertEqual({router: snapshot.active_agent for router, snapshot in inventory.routers.items()},
                         {healthy: self.az2_n1, no_active: None, lost: None})
        self.assertEqual(inventory.inventory[self.az1_n1], L3AgentSnapshot(
            host="az1-n1", standby_routers=[healthy], unknown_routers=[lost], is_usable=False))
        self.assertIn("(1 routers in unknown state)", str(inventory))

    def test_router_deleted_and_agent_registered_in_the_meantime(self):
        deleted = self.neutron.add_router(self.az1_n1)
        router = self.neutron.add_router(self.az1_n1)

        def on_request(method, path):
            if "l3-agents" in path and deleted in self.neutron.routers:
                self.neutron.delete_router(deleted)
                self.neutron.states[router, self.neutron.add_agent("new")] = "standby"
        self.neutron.on_request = on_request
        inventory = agent_inventory.AgentInventory(self.conn)
        self.assertEqual(inventory.routers.keys(), {router})
        self.assertEqual(inventory.routers[router].description, "az1-n1: active, new: standby")

    def test_refresh_router(self):
        router = self.neutron.add_router(self.az1_n1, [self.az2_n1])
        inventory = agent_inventory.AgentInventory(self.conn, {router: 10})
        self.neutron.states[router, self.az1_n1] = "standby"
        self.neutron.states[router, self.az2_n1] = "active"
        inventory.refresh_router(router)
        self.assertEqual(inventory.inventory[self.az1_n1], L3AgentSnapshot(host="az1-n1", standby_routers=[router]))
        self.assertEqual(inventory.inventory[self.az2_n1],
                         L3AgentSnapshot(host="az2-n1", active_routers={router: 10}, usage=10))
        self.neutron.delete_router(router)
        inventory.refresh_router(router)
        self.assertEqual(inventory.routers, {})

    def test_move_router_on_one_of_its_standbys(self):
        router = self.neutron.add_router(self.az1_n1, [self.az2_n1])
        inventory = agent_inventory.AgentInventory(self.conn)
        inventory.move_router(router, self.az2_n1, [self.az1_n1, self.az2_n1])
        self.assertEqual(inventory.inventory[self.az2_n1].standby_routers, [])
        self.assertEqual(inventory.inventory[self.az1_n1].standby_routers, [router])

    def test_token_revoked(self):
        router = self.neutron.add_router(self.az1_n1)
        for failures, is_loaded in ((1, True), (2, False)):
            answers = [(401, {})] * failures
            self.neutron.on_request = lambda method, path, answers=answers: (
                answers.pop() if "l3-agents" in path and answers else None)
            with self.subTest(failures):
                if is_loaded:
                    self.assertEqual(agent_inventory.AgentInventory(self.conn).routers.keys(), {router})
                else:
                    self.assertRaises(AgentInventoryError, agent_inventory.AgentInventory, self.conn)

    def test_openstack_error(self):
        router = self.neutron.add_router(self.az1_n1)
        inventory = agent_inventory.AgentInventory(self.conn)
        for answer in (requests.exceptions.ConnectionError("down"), (403, {})):
            self.neutron.on_request = lambda method, path, answer=answer: answer
            with self.subTest(answer):
                with self.assertRaises(AgentInventoryError):
                    agent_inventory.AgentInventory(self.conn)
                with self.assertRaises(AgentInventoryError):
                    inventory.refresh_router(router)
