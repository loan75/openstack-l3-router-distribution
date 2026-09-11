from unittest import TestCase, mock

from router_distribution import distribution
from router_distribution.exceptions import NoTargetEvacuationFound


@mock.patch('router_distribution.distribution._log')
@mock.patch('router_distribution.distribution.AgentInventory')
@mock.patch('router_distribution.distribution.OpenstackRouter')
class TestInitDistribution(TestCase):
    @mock.patch('router_distribution.distribution.RouterDistribution.fill_router_to_distribute')
    @mock.patch('router_distribution.distribution.RouterDistribution.update_target_usage_per_agent')
    def test_distribution_init(self, update_mock, fill_mock, openstack_router_mock, agent_inventory_mock, log_mock):
        conn_mock = mock.MagicMock()
        agent_inventory = mock.MagicMock()
        agent_inventory_mock.return_value = agent_inventory
        log = mock.MagicMock()
        log_mock.setup_logging.return_value = log
        openstack_router = mock.MagicMock()
        openstack_router_mock.return_value = openstack_router
        agents_to_distribute = {"agent_ditribute_1", "agent_ditribute_2"}
        target_active_agents = {"target_active"}
        target_standby_agents = {"target_standby"}
        excluded_routers = {"exclude"}
        sleep_timer = 30
        dry_run = True

        router_distribution = distribution.RouterDistribution(conn_mock, agents_to_distribute, target_active_agents,
                                                              target_standby_agents, excluded_routers, sleep_timer,
                                                              dry_run)
        agent_inventory_mock.assert_called_once_with(conn_mock)
        log_mock.setup_logging.assert_called_once_with("router_distribution")
        openstack_router_mock.assert_called_once_with(conn_mock, dry_run)

        update_mock.assert_called_once()
        fill_mock.assert_called_once()

        self.assertEqual(router_distribution._agent_inventory,
                         agent_inventory_mock.return_value)
        self.assertEqual(
            router_distribution._agents_to_distribute, agents_to_distribute)
        self.assertEqual(router_distribution._conn,  conn_mock)
        self.assertEqual(
            router_distribution._excluded_routers,  excluded_routers)
        self.assertEqual(router_distribution._logger,
                         log_mock.setup_logging.return_value)
        self.assertEqual(router_distribution._openstack_router,
                         openstack_router_mock.return_value)
        self.assertEqual(router_distribution._routers_to_distribute,  {})
        self.assertEqual(router_distribution._sleep_timer,  sleep_timer)
        self.assertEqual(
            router_distribution._target_active_agents, target_active_agents)
        self.assertEqual(router_distribution._target_usage_per_agent,  0)
        self.assertEqual(
            router_distribution._target_standby_agents,  target_standby_agents)


class TestDistributionOperations(TestCase):

    @mock.patch('router_distribution.distribution._log')
    @mock.patch('router_distribution.distribution.AgentInventory')
    @mock.patch('router_distribution.distribution.OpenstackRouter')
    @mock.patch('router_distribution.distribution.RouterDistribution.fill_router_to_distribute')
    @mock.patch('router_distribution.distribution.RouterDistribution.update_target_usage_per_agent')
    def setUp(self, update_mock, fill_mock, openstack_router_mock, agent_inventory_mock, log_mock):
        conn_mock = mock.MagicMock()
        agent_inventory = mock.MagicMock()
        agent_inventory_mock.return_value = agent_inventory
        log = mock.MagicMock()
        log_mock.setup_logging.return_value = log
        openstack_router = mock.MagicMock()
        openstack_router_mock.return_value = openstack_router
        agents_to_distribute = [
            "11111111-1111-1111-1111-111111111111", "33333333-3333-3333-3333-333333333333"]
        target_active_agents = [
            "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"]
        target_standby_agents = [
            "33333333-3333-3333-3333-333333333333", "44444444-4444-4444-4444-444444444444"]
        excluded_routers = ["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"]
        sleep_timer = 30
        dry_run = True

        router1 = mock.MagicMock()
        router2 = mock.MagicMock()
        router3 = mock.MagicMock()
        router4 = mock.MagicMock()
        router1.id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        router2.id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        router3.id = "cccccccc-cccc-cccc-cccc-cccccccccccc"
        router4.id = "dddddddd-dddd-dddd-dddd-dddddddddddd"
        router_agent_ditribute_1 = [router1, router2]
        router_agent_ditribute_2 = [router3, router4]
        conn_mock.network.agent_hosted_routers.side_effect = [
            router_agent_ditribute_1, router_agent_ditribute_2]

        self.router_distribution = distribution.RouterDistribution(conn_mock, agents_to_distribute,
                                                                   target_active_agents, target_standby_agents,
                                                                   excluded_routers, sleep_timer, dry_run)

    @mock.patch('router_distribution.distribution.RouterDistribution.remove_target_active_agent')
    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    def test_check_already_isolated_overloaded_routers_ok(self, time_mock, pop_routers_to_distribute_mock,
                                                          remove_target_active_agent_mock):

        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
            'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
        }
        self.router_distribution._target_active_agents = [
            "11111111-1111-1111-1111-111111111111",
            "22222222-2222-2222-2222-222222222222"]
        self.router_distribution._target_usage_per_agent = 70
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
                },
                'usage': 100,
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
                },
                'usage': 40,
                'host': "agent2",
            }
        }

        self.router_distribution.check_already_isolated_overloaded_routers()

        target_agent = "11111111-1111-1111-1111-111111111111"
        target_router = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"

        self.router_distribution._openstack_router.openstack_migrate_router.assert_called_once_with(
            target_router, target_agent, self.router_distribution._target_standby_agents)
        self.router_distribution._agent_inventory.move_router.assert_called_once_with(
            target_router, target_agent, self.router_distribution._target_standby_agents)
        pop_routers_to_distribute_mock.assert_called_once_with(
            target_router)
        remove_target_active_agent_mock.assert_called_once_with(target_agent)
        time_mock.sleep.assert_called_with(
            self.router_distribution._sleep_timer)

    @mock.patch('router_distribution.distribution.RouterDistribution.remove_target_active_agent')
    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    def test_check_already_isolated_overloaded_routers_ko(self, time_mock, pop_routers_to_distribute_mock,
                                                          remove_target_active_agent_mock):

        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
            'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
        }
        self.router_distribution._target_active_agents = [
            "11111111-1111-1111-1111-111111111111",
            "22222222-2222-2222-2222-222222222222"]
        self.router_distribution._target_usage_per_agent = 70
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
                },
                'usage': 120,
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,

                },
                'usage': 20,
                'host': "agent2",
            }
        }

        self.router_distribution.check_already_isolated_overloaded_routers()

        self.router_distribution._openstack_router.openstack_migrate_router.assert_not_called()
        self.router_distribution._agent_inventory.move_router.assert_not_called()
        pop_routers_to_distribute_mock.assert_not_called()
        remove_target_active_agent_mock.assert_not_called()
        time_mock.sleep.assert_not_called()

    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    def test_check_correctly_placed_routers(self, time_mock, pop_routers_to_distribute_mock):

        self.router_distribution._target_usage_per_agent = 100
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 10,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 10,
                },
                'host': "agent1",
            }
        }
        self.router_distribution._routers_to_distribute = [
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"]

        self.router_distribution.check_correctly_placed_routers()

        pop_mock_calls = [mock.call("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"),
                          mock.call("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")]
        pop_routers_to_distribute_mock.assert_has_calls(
            pop_mock_calls, any_order=True)

        migration_standby_mock_calls = [
            mock.call("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                      self.router_distribution._target_standby_agents),
            mock.call("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
                      self.router_distribution._target_standby_agents)
        ]
        self.router_distribution._openstack_router.openstack_migrate_standby_router.assert_has_calls(
            migration_standby_mock_calls, any_order=True)

        move_calls = [mock.call("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "11111111-1111-1111-1111-111111111111",
                                self.router_distribution._target_standby_agents),
                      mock.call("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", "11111111-1111-1111-1111-111111111111",
                                self.router_distribution._target_standby_agents)]
        self.router_distribution._agent_inventory.move_standby_router.assert_has_calls(
            move_calls, any_order=True)
        time_mock.sleep.assert_called_with(
            self.router_distribution._sleep_timer)

    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    def test_check_correctly_placed_routers_too_big_routers(self, time_mock, pop_routers_to_distribute_mock):

        self.router_distribution._target_usage_per_agent = 10
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 100,
                },
                'host': "agent1",
            }
        }

        self.router_distribution.check_correctly_placed_routers()

        pop_routers_to_distribute_mock.assert_not_called()
        self.router_distribution._openstack_router.openstack_migrate_standby_router.assert_not_called()
        self.router_distribution._agent_inventory.move_standby_router.assert_not_called()
        time_mock.sleep.assert_not_called()

    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    def test_check_correctly_placed_routers_exceed_usage(self, time_mock, pop_routers_to_distribute_mock):

        self.router_distribution._target_usage_per_agent = 20
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 10,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 10,
                },
                'host': "agent1",
            }
        }

        self.router_distribution.check_correctly_placed_routers()

        pop_mock_calls = [mock.call("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"),
                          mock.call("cccccccc-cccc-cccc-cccc-cccccccccccc")]
        pop_routers_to_distribute_mock.assert_has_calls(
            pop_mock_calls, any_order=True)

        migrate_standby_mock_calls = [mock.call("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                                                self.router_distribution._target_standby_agents),
                                      mock.call("cccccccc-cccc-cccc-cccc-cccccccccccc",
                                                self.router_distribution._target_standby_agents)]
        self.router_distribution._openstack_router.openstack_migrate_standby_router.assert_has_calls(
            migrate_standby_mock_calls, any_order=True)

        move_calls = [mock.call("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "11111111-1111-1111-1111-111111111111",
                                self.router_distribution._target_standby_agents),
                      mock.call("cccccccc-cccc-cccc-cccc-cccccccccccc", "11111111-1111-1111-1111-111111111111",
                                self.router_distribution._target_standby_agents)]
        self.router_distribution._agent_inventory.move_standby_router.assert_has_calls(
            move_calls, any_order=True)
        time_mock.sleep.assert_called_with(
            self.router_distribution._sleep_timer)

    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    def test_check_correctly_placed_routers_on_active_target(self, time_mock, pop_routers_to_distribute_mock):

        self.router_distribution._target_usage_per_agent = 100
        self.router_distribution._target_active_agents = [
            "22222222-2222-2222-2222-222222222222"]
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 10,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 10,

                },
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 10,
                },
                'host': "agent2",
            }
        }

        self.router_distribution.check_correctly_placed_routers()

        pop_routers_to_distribute_mock.assert_called_once_with(
            'cccccccc-cccc-cccc-cccc-cccccccccccc')
        self.router_distribution._openstack_router.openstack_migrate_standby_router.assert_called_once_with(
            'cccccccc-cccc-cccc-cccc-cccccccccccc', self.router_distribution._target_standby_agents)
        self.router_distribution._agent_inventory.move_standby_router.assert_called_once_with(
            "cccccccc-cccc-cccc-cccc-cccccccccccc", "22222222-2222-2222-2222-222222222222",
            self.router_distribution._target_standby_agents)
        time_mock.sleep.assert_called_with(
            self.router_distribution._sleep_timer)

    @mock.patch('router_distribution.distribution.time')
    def test_distribute_leftover_routers(self, time_mock):
        def pop_routers_to_distribute(router):
            self.router_distribution._routers_to_distribute.pop(router)
        self.router_distribution.pop_routers_to_distribute = mock.MagicMock(
            side_effect=pop_routers_to_distribute)

        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 20,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 100,
        }
        self.router_distribution._target_active_agents = [
            "33333333-3333-3333-3333-333333333333",
            "44444444-4444-4444-4444-444444444444"]
        self.router_distribution._target_usage_per_agent = 200
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 20,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 100,
                    'dddddddd-dddd-dddd-dddd-dddddddddddd': 100,
                },
                'usage': 220,
                'host': "agent1",
            },
            '33333333-3333-3333-3333-333333333333': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 100,
                },
                'usage': 100,
                'host': "agent3",
            },
            '44444444-4444-4444-4444-444444444444': {
                'active_routers': {
                    'eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee': 80,
                },
                'usage': 80,
                'host': "agent4",
            }
        }

        self.router_distribution.distribute_leftover_routers()

        move_calls = [
            mock.call(
                router, "44444444-4444-4444-4444-444444444444", self.router_distribution._target_standby_agents)
            for router in self.router_distribution._routers_to_distribute]

        pop_calls = [
            mock.call(router)
            for router in self.router_distribution._routers_to_distribute]

        self.router_distribution._openstack_router.openstack_migrate_router.assert_has_calls(
            move_calls)
        self.router_distribution._agent_inventory.move_router.assert_has_calls(
            move_calls)
        self.router_distribution.pop_routers_to_distribute.assert_has_calls(
            pop_calls)
        time_mock.sleep.assert_called_with(
            self.router_distribution._sleep_timer)

    @mock.patch('router_distribution.distribution.time')
    def test_evacuate_agent(self, time_mock):
        evacuated_agent = "11111111-1111-1111-1111-111111111111"
        self.router_distribution._target_active_agents = [
            "22222222-2222-2222-2222-222222222222", "33333333-3333-3333-3333-333333333333"]
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 10,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 10,
                    'dddddddd-dddd-dddd-dddd-dddddddddddd': 10,

                },
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 10,
                },
                'host': "agent2",
            },
            '33333333-3333-3333-3333-333333333333': {
                'active_routers': {},
                'host': "agent3",
            }
        }

        self.router_distribution.evacuate_agent(evacuated_agent)

        migrate_router_calls = [mock.call(
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", mock.ANY, self.router_distribution._target_standby_agents),
            mock.call(
            "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", mock.ANY, self.router_distribution._target_standby_agents),
            mock.call(
            "dddddddd-dddd-dddd-dddd-dddddddddddd", mock.ANY, self.router_distribution._target_standby_agents)]
        self.router_distribution._openstack_router.openstack_migrate_router.assert_has_calls(
            migrate_router_calls, any_order=True)
        self.router_distribution._agent_inventory.move_router.assert_has_calls(
            migrate_router_calls, any_order=True)
        time_mock.sleep.assert_called_with(
            self.router_distribution._sleep_timer)

    @mock.patch('router_distribution.distribution.time')
    def test_evacuate_agent_with_exclusion(self, time_mock):
        evacuated_agent = "11111111-1111-1111-1111-111111111111"
        exclude_router = ["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                          "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"]

        self.router_distribution._target_active_agents = [
            "22222222-2222-2222-2222-222222222222", "33333333-3333-3333-3333-333333333333"]
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 10,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 10,
                    'dddddddd-dddd-dddd-dddd-dddddddddddd': 10,
                },
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 10,
                },
                'host': "agent2",
            },
            '33333333-3333-3333-3333-333333333333': {
                'active_routers': {},
                'host': "agent3",
            }
        }

        self.router_distribution.evacuate_agent(
            evacuated_agent, exclude_router)

        self.router_distribution._openstack_router.openstack_migrate_router.assert_called_once_with(
            "dddddddd-dddd-dddd-dddd-dddddddddddd", mock.ANY, self.router_distribution._target_standby_agents)
        self.router_distribution._agent_inventory.move_router.assert_called_once_with(
            "dddddddd-dddd-dddd-dddd-dddddddddddd", mock.ANY, self.router_distribution._target_standby_agents)
        time_mock.sleep.assert_called_once_with(
            self.router_distribution._sleep_timer)

    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    def test_fill_agent(self, time_mock, pop_routers_to_distribute_mock):

        self.router_distribution._routers_to_distribute = {
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa": 10}
        self.router_distribution._target_active_agents = [
            "33333333-3333-3333-3333-333333333333"]
        self.router_distribution._target_usage_per_agent = 100
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 10,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 10,
                    'dddddddd-dddd-dddd-dddd-dddddddddddd': 10,
                },
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 10,
                },
                'host': "agent2",
            },
            '33333333-3333-3333-3333-333333333333': {
                'active_routers': {},
                'usage': 0,
                'host': "agent3",
            }
        }

        result = self.router_distribution.fill_agent()

        self.assertTrue(result)

        self.router_distribution._openstack_router.openstack_migrate_router.assert_called_once_with(
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "33333333-3333-3333-3333-333333333333",
            self.router_distribution._target_standby_agents)
        self.router_distribution._agent_inventory.move_router.assert_called_once_with(
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "33333333-3333-3333-3333-333333333333",
            self.router_distribution._target_standby_agents)
        pop_routers_to_distribute_mock.assert_called_once_with(
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        time_mock.sleep.assert_called_with(
            self.router_distribution._sleep_timer)

    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    def test_fill_agent_big_router(self, time_mock, pop_routers_to_distribute_mock):

        self.router_distribution._routers_to_distribute = {
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa": 100}
        self.router_distribution._target_active_agents = [
            "33333333-3333-3333-3333-333333333333"]
        self.router_distribution._target_usage_per_agent = 10
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 100,
                    'dddddddd-dddd-dddd-dddd-dddddddddddd': 100,
                },
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 100,
                },
                'host': "agent2",
            },
            '33333333-3333-3333-3333-333333333333': {
                'active_routers': {},
                'usage': 0,
                'host': "agent3",
            }
        }

        result = self.router_distribution.fill_agent()

        self.assertFalse(result)

        self.router_distribution._openstack_router.openstack_migrate_router.assert_not_called()
        self.router_distribution._agent_inventory.move_router.assert_not_called()
        pop_routers_to_distribute_mock.assert_not_called()
        time_mock.sleep.assert_not_called()

    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    def test_fill_agent_full(self, time_mock, pop_routers_to_distribute_mock):

        self.router_distribution._routers_to_distribute = {
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa": 100}
        self.router_distribution._target_active_agents = [
            "33333333-3333-3333-3333-333333333333"]
        self.router_distribution._target_usage_per_agent = 10
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 100,
                    'dddddddd-dddd-dddd-dddd-dddddddddddd': 100,
                },
                'host': "agent1",
            },
            '33333333-3333-3333-3333-333333333333': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 100,
                },
                'usage': 100,
                'host': "agent3",
            },
        }

        result = self.router_distribution.fill_agent()

        self.assertFalse(result)

        self.router_distribution._openstack_router.openstack_migrate_router.assert_not_called()
        self.router_distribution._agent_inventory.move_router.assert_not_called()
        pop_routers_to_distribute_mock.assert_not_called()
        time_mock.sleep.assert_not_called()

    def test_fill_router_to_distribute(self):

        self.router_distribution.fill_router_to_distribute()

        exclude_calls = [
            mock.call(agent) for agent in self.router_distribution._agents_to_distribute]
        self.router_distribution._conn.network.agent_hosted_routers.assert_has_calls(
            exclude_calls)

    @mock.patch('router_distribution.distribution.RouterDistribution.evacuate_agent')
    @mock.patch('router_distribution.distribution.RouterDistribution.remove_target_active_agent')
    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    @mock.patch('router_distribution.distribution.NoTargetEvacuationFound')
    def test_isolate_overloaded_routers_ok(self, exception_mock, time_mock, pop_routers_to_distribute_mock,
                                           remove_target_active_agent_mock, evacuate_agent_mock):

        self.router_distribution._excluded_routers = []
        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
            'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
            'dddddddd-dddd-dddd-dddd-dddddddddddd': 20,
            'ffffffff-ffff-ffff-ffff-ffffffffffff': 20,
        }
        self.router_distribution._target_active_agents = [
            "11111111-1111-1111-1111-111111111111",
            "22222222-2222-2222-2222-222222222222"]
        self.router_distribution._target_usage_per_agent = 90
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
                },
                'usage': 120,
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
                    'dddddddd-dddd-dddd-dddd-dddddddddddd': 20,
                    'ffffffff-ffff-ffff-ffff-ffffffffffff': 20,
                },
                'usage': 60,
                'host': "agent2",
            }
        }

        self.router_distribution.isolate_overloaded_routers()

        evacuate_agent_mock.assert_called_once_with(
            "11111111-1111-1111-1111-111111111111", ["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"])
        self.router_distribution._openstack_router.openstack_migrate_router.assert_called_once_with(
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "11111111-1111-1111-1111-111111111111",
            self.router_distribution._target_standby_agents)
        self.router_distribution._agent_inventory.move_router.assert_called_once_with(
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "11111111-1111-1111-1111-111111111111",
            self.router_distribution._target_standby_agents)
        pop_routers_to_distribute_mock.assert_called_once_with(
            "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        remove_target_active_agent_mock.assert_called_once_with(
            "11111111-1111-1111-1111-111111111111")
        time_mock.sleep.assert_called_with(
            self.router_distribution._sleep_timer)

    @mock.patch('router_distribution.distribution.RouterDistribution.evacuate_agent')
    @mock.patch('router_distribution.distribution.RouterDistribution.remove_target_active_agent')
    @mock.patch('router_distribution.distribution.RouterDistribution.pop_routers_to_distribute')
    @mock.patch('router_distribution.distribution.time')
    @mock.patch('router_distribution.distribution.NoTargetEvacuationFound')
    def test_isolate_overloaded_routers_not_trigger(self, exception_mock, time_mock, pop_routers_to_distribute_mock,
                                                    remove_target_active_agent_mock, evacuate_agent_mock):

        self.router_distribution._excluded_routers = []
        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 10,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 10,
            'cccccccc-cccc-cccc-cccc-cccccccccccc': 10,
            'dddddddd-dddd-dddd-dddd-dddddddddddd': 10,
            'ffffffff-ffff-ffff-ffff-ffffffffffff': 10,
        }
        self.router_distribution._target_active_agents = [
            "11111111-1111-1111-1111-111111111111",
            "22222222-2222-2222-2222-222222222222"]
        self.router_distribution._target_usage_per_agent = 25
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 10,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 10,
                },
                'usage': 20,
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 10,
                    'dddddddd-dddd-dddd-dddd-dddddddddddd': 10,
                    'ffffffff-ffff-ffff-ffff-ffffffffffff': 10,
                },
                'usage': 30,
                'host': "agent2",
            }
        }

        self.router_distribution.isolate_overloaded_routers()

        evacuate_agent_mock.assert_not_called()
        self.router_distribution._openstack_router.openstack_migrate_router.assert_not_called()
        self.router_distribution._agent_inventory.move_router.assert_not_called()
        pop_routers_to_distribute_mock.assert_not_called()
        remove_target_active_agent_mock.assert_not_called()
        time_mock.sleep.assert_not_called()

    @mock.patch('router_distribution.distribution.NoTargetEvacuationFound')
    def test_isolate_overloaded_routers_except(self, exception_mock):

        self.router_distribution._excluded_routers = [
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb', 'ffffffff-ffff-ffff-ffff-ffffffffffff']
        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
            'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
            'dddddddd-dddd-dddd-dddd-dddddddddddd': 20,
            'ffffffff-ffff-ffff-ffff-ffffffffffff': 20,
        }
        self.router_distribution._target_active_agents = [
            "11111111-1111-1111-1111-111111111111",
            "22222222-2222-2222-2222-222222222222"]
        self.router_distribution._target_usage_per_agent = 90
        self.router_distribution._agent_inventory.inventory = {
            '11111111-1111-1111-1111-111111111111': {
                'active_routers': {
                    'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
                    'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
                },
                'usage': 120,
                'host': "agent1",
            },
            '22222222-2222-2222-2222-222222222222': {
                'active_routers': {
                    'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
                    'dddddddd-dddd-dddd-dddd-dddddddddddd': 20,
                    'ffffffff-ffff-ffff-ffff-ffffffffffff': 20,
                },
                'usage': 60,
                'host': "agent2",
            }
        }

        exception_mock.side_effect = Exception

        with self.assertRaises(Exception):
            self.router_distribution.isolate_overloaded_routers()

    def test_pop_routers_to_distribute(self):
        router = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        self.router_distribution._routers_to_distribute = {router: 100}

        self.assertTrue(
            router in self.router_distribution._routers_to_distribute)
        self.router_distribution.pop_routers_to_distribute(router)
        self.assertTrue(
            router not in self.router_distribution._routers_to_distribute)

    @mock.patch('router_distribution.distribution.RouterDistribution.update_target_usage_per_agent')
    def test_remove_target_active_agent(self, update_mock):

        self.router_distribution._target_active_agents = [
            "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"]
        agent = "11111111-1111-1111-1111-111111111111"

        self.assertTrue(
            agent in self.router_distribution._target_active_agents)

        self.router_distribution.remove_target_active_agent(agent)

        update_mock.assert_called_once()
        self.assertFalse(
            agent in self.router_distribution._target_active_agents)

    @mock.patch('router_distribution.distribution.RouterDistribution.check_already_isolated_overloaded_routers')
    @mock.patch('router_distribution.distribution.RouterDistribution.isolate_overloaded_routers')
    @mock.patch('router_distribution.distribution.RouterDistribution.check_correctly_placed_routers')
    @mock.patch('router_distribution.distribution.RouterDistribution.fill_agent')
    @mock.patch('router_distribution.distribution.RouterDistribution.distribute_leftover_routers')
    def test_run_distribution(self, distribute_leftover_routers_mock, fill_agent_mock,
                              check_correctly_placed_routers_mock, isolate_overloaded_routers_mock,
                              check_already_isolated_overloaded_routers):

        def pop_fill_agent_mock():
            self.router_distribution._routers_to_distribute.popitem()
            return True
        fill_agent_mock.side_effect = pop_fill_agent_mock

        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 20,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
            'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
            'dddddddd-dddd-dddd-dddd-dddddddddddd': 20,
            'ffffffff-ffff-ffff-ffff-ffffffffffff': 20,
        }
        int_routers_to_move = len(
            self.router_distribution._routers_to_distribute)
        fill_agent_mock.return_value = True

        self.router_distribution.run_distribution()

        check_already_isolated_overloaded_routers.assert_called_once()
        isolate_overloaded_routers_mock.assert_called_once()
        check_correctly_placed_routers_mock.assert_called_once()
        self.assertEqual(fill_agent_mock.call_count, int_routers_to_move)
        self.assertEqual(
            distribute_leftover_routers_mock.call_count, 0)

    @mock.patch('router_distribution.distribution.RouterDistribution.check_already_isolated_overloaded_routers')
    @mock.patch('router_distribution.distribution.RouterDistribution.isolate_overloaded_routers')
    @mock.patch('router_distribution.distribution.RouterDistribution.check_correctly_placed_routers')
    @mock.patch('router_distribution.distribution.RouterDistribution.fill_agent')
    @mock.patch('router_distribution.distribution.RouterDistribution.distribute_leftover_routers')
    def test_run_distribution(self, distribute_leftover_routers_mock, fill_agent_mock,
                              check_correctly_placed_routers_mock, isolate_overloaded_routers_mock,
                              check_already_isolated_overloaded_routers):

        def pop_fill_agent_mock():
            if len(self.router_distribution._routers_to_distribute) > 1:
                self.router_distribution._routers_to_distribute.popitem()
                return True
            else:
                return False

        fill_agent_mock.side_effect = pop_fill_agent_mock

        def pop_distribute_leftover_routers_mock():
            self.router_distribution._routers_to_distribute.popitem()

        distribute_leftover_routers_mock.side_effect = pop_distribute_leftover_routers_mock

        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 20,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
            'cccccccc-cccc-cccc-cccc-cccccccccccc': 20,
            'dddddddd-dddd-dddd-dddd-dddddddddddd': 20,
            'ffffffff-ffff-ffff-ffff-ffffffffffff': 20,
        }
        int_routers_to_move = len(
            self.router_distribution._routers_to_distribute)
        fill_agent_mock.return_value = True

        self.router_distribution.run_distribution()

        check_already_isolated_overloaded_routers.assert_called_once()
        isolate_overloaded_routers_mock.assert_called_once()
        check_correctly_placed_routers_mock.assert_called_once()
        self.assertEqual(fill_agent_mock.call_count, int_routers_to_move)
        self.assertEqual(
            distribute_leftover_routers_mock.call_count, 1)

    def test_update_target_usage_per_agent(self):
        self.router_distribution._target_usage_per_agent = 0
        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
        }
        self.router_distribution._target_active_agents = [
            "11111111-1111-1111-1111-111111111111",
            "22222222-2222-2222-2222-222222222222"
        ]

        self.assertEqual(self.router_distribution._target_usage_per_agent, 0)
        self.router_distribution.update_target_usage_per_agent()
        self.assertEqual(self.router_distribution._target_usage_per_agent, 60)

    def test_update_target_usage_per_agent_no_router(self):
        self.router_distribution._target_usage_per_agent = 10
        self.router_distribution._routers_to_distribute = {}
        self.router_distribution._target_active_agents = [
            "11111111-1111-1111-1111-111111111111",
            "22222222-2222-2222-2222-222222222222"
        ]

        self.assertEqual(self.router_distribution._target_usage_per_agent, 10)
        self.router_distribution.update_target_usage_per_agent()
        self.assertEqual(self.router_distribution._target_usage_per_agent, 0)

    def test_update_target_usage_per_agent_no_agent(self):
        self.router_distribution._target_usage_per_agent = 10
        self.router_distribution._routers_to_distribute = {
            'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa': 100,
            'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb': 20,
        }
        self.router_distribution._target_active_agents = []

        self.assertEqual(self.router_distribution._target_usage_per_agent, 10)
        self.router_distribution.update_target_usage_per_agent()
        self.assertEqual(self.router_distribution._target_usage_per_agent, 0)
