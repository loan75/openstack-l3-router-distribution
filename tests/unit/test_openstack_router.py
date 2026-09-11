from unittest import TestCase, mock

from router_distribution import openstack_router


@mock.patch('router_distribution.openstack_router.Connection')
@mock.patch('router_distribution.openstack_router._log')
class TestUtils(TestCase):

    def test_init_dry_run(self, _, __):
        dry_run = True
        openstack = openstack_router.OpenstackRouter("conn", dry_run)
        self.assertEqual(openstack.dry_run, dry_run)

    def test_init_conn(self, _, __):
        conn = "conn"
        openstack = openstack_router.OpenstackRouter(conn, False)
        self.assertEqual(openstack.conn, conn)

    def test_openstack_migrate_router_check_called(self, _, __):
        with mock.patch('router_distribution.openstack_router.OpenstackRouter.'
                        'openstack_migrate_active_router') as mock_active_router, \
                mock.patch('router_distribution.openstack_router.OpenstackRouter.'
                           'openstack_migrate_standby_router') as mock_standby_router:
            target_router = "router1"
            target_active_agent = "agent1"
            target_standby_agents = {"agent2", "agent3"}
            openstack_router.OpenstackRouter("conn", False).openstack_migrate_router(
                target_router, target_active_agent, target_standby_agents)
            mock_active_router.assert_called_once_with(
                target_router, target_active_agent)
            mock_standby_router.assert_called_once_with(
                target_router, target_standby_agents)

    def test_openstack_migrate_active_router_dry_run(self, _, conn_mock):
        target_router = "router1"
        target_active_agent = "agent1"
        openstack = openstack_router.OpenstackRouter(conn_mock, True)
        openstack.openstack_migrate_active_router(
            target_router, target_active_agent)
        conn_mock.network.get_router.assert_not_called()
        conn_mock.network.routers_hosting_l3_agents.assert_not_called()
        conn_mock.network.add_router_to_agent.assert_not_called()
        conn_mock.network.remove_router_from_agent.assert_not_called()

    @mock.patch('router_distribution.openstack_router.wait')
    def test_openstack_migrate_active_router_not_dry_run(self, _, __, conn_mock):
        target_router = "router1"
        target_active_agent = "agent1"

        openstack_router_mock = mock.MagicMock()
        openstack_active_agent_mock = mock.MagicMock()
        openstack_standby_agent_mock_1 = mock.MagicMock()
        openstack_standby_agent_mock_2 = mock.MagicMock()
        openstack_standby_agent_mock_3 = mock.MagicMock()
        openstack_standby_agents_mock = [openstack_standby_agent_mock_1,
                                         openstack_standby_agent_mock_2, openstack_standby_agent_mock_3]

        conn_mock.network.get_router.return_value = openstack_router_mock
        conn_mock.network.routers_hosting_l3_agents.side_effect = [
            openstack_standby_agents_mock, iter([openstack_active_agent_mock])]

        deleted_calls = [mock.call(openstack_standby_agent_mock_1.id, openstack_router_mock),
                         mock.call(openstack_standby_agent_mock_2.id,
                                   openstack_router_mock),
                         mock.call(openstack_standby_agent_mock_3.id,
                                   openstack_router_mock),
                         mock.call(openstack_active_agent_mock.id, openstack_router_mock),]

        openstack = openstack_router.OpenstackRouter(conn_mock, False)
        openstack.openstack_migrate_active_router(
            target_router, target_active_agent)

        conn_mock.network.get_router.assert_called_once_with(target_router)
        conn_mock.network.remove_router_from_agent.assert_has_calls(
            deleted_calls)
        conn_mock.network.routers_hosting_l3_agents.assert_called()
        conn_mock.network.add_router_to_agent.assert_called_once_with(
            target_active_agent, openstack_router_mock)

    @mock.patch('router_distribution.openstack_router.wait')
    def test_openstack_migrate_active_router_already_ok(self, _, __, conn_mock):
        target_router = "router1"
        target_active_agent = "agent1"

        openstack_router_mock = mock.MagicMock()
        openstack_active_agent_mock = mock.MagicMock()
        openstack_standby_agents_mock = []

        openstack_active_agent_mock.id = "agent1"
        conn_mock.network.get_router.return_value = openstack_router_mock
        conn_mock.network.routers_hosting_l3_agents.side_effect = [
            openstack_standby_agents_mock, iter([openstack_active_agent_mock])]

        openstack = openstack_router.OpenstackRouter(conn_mock, False)
        openstack.openstack_migrate_active_router(
            target_router, target_active_agent)

        conn_mock.network.get_router.assert_called_once_with(target_router)
        conn_mock.network.routers_hosting_l3_agents.assert_called()
        conn_mock.network.remove_router_from_agent.assert_not_called()
        conn_mock.network.add_router_to_agent.assert_not_called()

    def test_openstack_migrate_standby_router_dry_run(self, _, conn_mock):
        target_router = "router1"
        target_standby_agents = {"agent2", "agent3"}
        openstack = openstack_router.OpenstackRouter(conn_mock, True)
        openstack.openstack_migrate_standby_router(
            target_router, target_standby_agents)
        conn_mock.network.get_router.assert_not_called()
        conn_mock.network.routers_hosting_l3_agents.assert_not_called()
        conn_mock.network.add_router_to_agent.assert_not_called()
        conn_mock.network.remove_router_from_agent.assert_not_called()

    @mock.patch('router_distribution.openstack_router.wait')
    def test_openstack_migrate_standby_router_not_dry_run(self, _, __, conn_mock):
        target_router = "router1"
        target_standby_agents = {"agent3", "agent4", "agent5"}

        openstack_router_mock = mock.MagicMock()
        openstack_active_agent_mock = mock.MagicMock()
        openstack_standby_agent_mock_1 = mock.MagicMock()
        openstack_standby_agent_mock_2 = mock.MagicMock()
        openstack_standby_agent_mock_3 = mock.MagicMock()
        openstack_standby_agent_mock_1.id = "agent1"
        openstack_standby_agent_mock_2.id = "agent2"
        openstack_standby_agent_mock_3.id = "agent3"
        openstack_standby_agents_mock = [openstack_standby_agent_mock_1,
                                         openstack_standby_agent_mock_2, openstack_standby_agent_mock_3]

        conn_mock.network.get_router.return_value = openstack_router_mock
        conn_mock.network.routers_hosting_l3_agents.side_effect = [
            iter([openstack_active_agent_mock]), openstack_standby_agents_mock, mock.MagicMock()]

        deleted_calls = [mock.call(openstack_standby_agent_mock_1.id, openstack_router_mock),
                         mock.call(openstack_standby_agent_mock_2.id,
                                   openstack_router_mock),]
        added_calls = [mock.call("agent4", openstack_router_mock),
                       mock.call("agent5", openstack_router_mock),]

        openstack = openstack_router.OpenstackRouter(conn_mock, False)
        openstack.openstack_migrate_standby_router(
            target_router, target_standby_agents)

        conn_mock.network.get_router.assert_called_once_with(target_router)
        conn_mock.network.remove_router_from_agent.assert_has_calls(
            deleted_calls)
        conn_mock.network.routers_hosting_l3_agents.assert_called()
        conn_mock.network.add_router_to_agent.assert_has_calls(
            added_calls, any_order=True)

    @mock.patch('router_distribution.openstack_router.wait')
    def test_openstack_migrate_standby_router_already_ok(self, _, __, conn_mock):
        target_router = "router1"
        target_standby_agents = {"agent3", "agent4"}

        openstack_router_mock = mock.MagicMock()
        openstack_active_agent_mock = mock.MagicMock()
        openstack_standby_agent_mock_1 = mock.MagicMock()
        openstack_standby_agent_mock_2 = mock.MagicMock()
        openstack_standby_agent_mock_1.id = "agent3"
        openstack_standby_agent_mock_2.id = "agent4"
        openstack_standby_agents_mock = [openstack_standby_agent_mock_1,
                                         openstack_standby_agent_mock_2]

        conn_mock.network.get_router.return_value = openstack_router_mock
        conn_mock.network.routers_hosting_l3_agents.side_effect = [
            iter([openstack_active_agent_mock]), openstack_standby_agents_mock, mock.MagicMock()]

        openstack = openstack_router.OpenstackRouter(conn_mock, False)
        openstack.openstack_migrate_standby_router(
            target_router, target_standby_agents)

        conn_mock.network.get_router.assert_called_once_with(target_router)
        conn_mock.network.remove_router_from_agent.assert_not_called()
        conn_mock.network.routers_hosting_l3_agents.assert_called()
        conn_mock.network.add_router_to_agent.assert_not_called()
