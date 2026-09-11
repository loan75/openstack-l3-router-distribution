import contextlib
import io
from argparse import ArgumentTypeError
from unittest import TestCase, mock

from router_distribution import __main__


@mock.patch('router_distribution.__main__.RouterDistribution')
@mock.patch('router_distribution.__main__.EXCLUDED_ROUTERS')
@mock.patch('router_distribution.__main__.uuid_regex_type')
@mock.patch('router_distribution.__main__.connect')
@mock.patch('router_distribution.__main__._log')
class TestMain(TestCase):
    def test_main_no_arg(self, _, __, ___, ____, _____):
        f = io.StringIO()
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(f):
            __main__.main([])
        self.assertEqual(cm.exception.code, 2)
        self.assertTrue(
            f"error: the following arguments are required: -d/--agents-to-distribute, "
            f"-a/--active-agents, -s/--standby-agents" in f.getvalue())

    def test_main_wrong_arg_format(self, _, __, regex_mock, ___, ____):
        f = io.StringIO()
        regex_mock.side_effect = ArgumentTypeError("invalid value")
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(f):
            __main__.main(
                ["-d", "toto", "-a", "6663ae0d-4f38-4533-a7fe-6c9fa780fa4e",
                 "-s", "7568e00f-73c2-4e7f-8509-9acc5557fef3"])
        self.assertEqual(cm.exception.code, 2)
        self.assertTrue(
            "error: argument -d/--agents-to-distribute: invalid value" in f.getvalue())

    def test_main_good(self, _, conn_mock, regex_mock, exclude_mock, distribution_mock):
        exclude_mock.return_value = []
        agents_to_distribute = "6663ae0d-4f38-4533-a7fe-6c9fa780fa4e"
        active_agents = "8a2fc1e6-9d86-4dd2-ba63-adaafcacea2e"
        standby_agents = "1ccbab75-c513-465d-901a-4ebe62f99517"
        regex_mock.side_effect = [
            agents_to_distribute, active_agents, standby_agents]
        timer = "15"
        dry_run = "--no-dry-run"
        __main__.main(
            ["-d", agents_to_distribute, "-a", active_agents, "-s", standby_agents, "-t", timer, dry_run])
        distribution_mock.assert_called_once_with(
            conn_mock(), [agents_to_distribute], [active_agents], [standby_agents], exclude_mock, int(timer), False)

    def test_main_check_default_values(self, _, conn_mock, regex_mock, exclude_mock, distribution_mock):
        exclude_mock.return_value = []
        agents_to_distribute = "6663ae0d-4f38-4533-a7fe-6c9fa780fa4e"
        active_agents = "8a2fc1e6-9d86-4dd2-ba63-adaafcacea2e"
        standby_agents = "1ccbab75-c513-465d-901a-4ebe62f99517"
        regex_mock.side_effect = [
            agents_to_distribute, active_agents, standby_agents]
        __main__.main(
            ["-d", agents_to_distribute, "-a", active_agents,
             "-s", standby_agents])
        distribution_mock.assert_called_once_with(
            conn_mock(), [agents_to_distribute], [active_agents], [standby_agents], exclude_mock, 10, True)

    def test_main_log_loop(self, log_mock, conn_mock, _, __, ___):

        logger_mock = mock.MagicMock()
        log_mock.setup_logging.return_value = logger_mock

        openstack_agent_mock_1 = mock.MagicMock()
        openstack_agent_mock_2 = mock.MagicMock()
        openstack_agent_mock_3 = mock.MagicMock()
        openstack_agent_mock_1.id = "agent1"
        openstack_agent_mock_2.id = "agent2"
        openstack_agent_mock_3.id = "agent3"
        openstack_agents_mock = [openstack_agent_mock_1,
                                 openstack_agent_mock_2, openstack_agent_mock_3]

        connection_mock = mock.MagicMock()
        conn_mock.return_value = connection_mock
        connection_mock.network.agents.return_value = openstack_agents_mock

        agents_to_distribute = "6663ae0d-4f38-4533-a7fe-6c9fa780fa4e"
        active_agents = "8a2fc1e6-9d86-4dd2-ba63-adaafcacea2e"
        standby_agents = "1ccbab75-c513-465d-901a-4ebe62f99517"
        __main__.main(
            ["-d", agents_to_distribute, "-a", active_agents,
             "-s", standby_agents])

        self.assertTrue(logger_mock.info.call_count, 11)
