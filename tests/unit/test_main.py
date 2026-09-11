import contextlib
import io
from argparse import ArgumentTypeError
from unittest import TestCase, mock

from router_distribution import __main__
from router_distribution.router_migrator import DEFAULT_POLL_INTERVAL_SECONDS, DEFAULT_POLL_TIMEOUT_SECONDS


@mock.patch('router_distribution.__main__.RouterDistribution')
@mock.patch('router_distribution.__main__.DEFAULT_EXCLUDED_ROUTERS', set())
@mock.patch('router_distribution.__main__.uuid_regex_type')
@mock.patch('router_distribution.__main__.connect')
@mock.patch('router_distribution.__main__._log')
class TestMain(TestCase):
    def test_main_no_arg(self, _, __, ___, distribution_mock):
        f = io.StringIO()
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(f):
            __main__.main([])
        self.assertEqual(cm.exception.code, 2)
        self.assertTrue(
            f"error: the following arguments are required: -d/--agents-to-distribute, "
            f"-a/--active-agents, -s/--standby-agents" in f.getvalue())

    def test_main_wrong_arg_format(self, _, __, regex_mock, distribution_mock):
        f = io.StringIO()
        regex_mock.side_effect = ArgumentTypeError("invalid value")
        with self.assertRaises(SystemExit) as cm, contextlib.redirect_stderr(f):
            __main__.main(
                ["-d", "toto", "-a", "6663ae0d-4f38-4533-a7fe-6c9fa780fa4e",
                 "-s", "7568e00f-73c2-4e7f-8509-9acc5557fef3"])
        self.assertEqual(cm.exception.code, 2)
        self.assertTrue(
            "error: argument -d/--agents-to-distribute: invalid value" in f.getvalue())

    def test_main_good(self, _, conn_mock, regex_mock, distribution_mock):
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
            conn_mock(), [agents_to_distribute], [active_agents], [standby_agents], set(), int(timer), False,
            {}, DEFAULT_POLL_INTERVAL_SECONDS, DEFAULT_POLL_TIMEOUT_SECONDS)

    def test_main_check_default_values(self, _, conn_mock, regex_mock, distribution_mock):
        agents_to_distribute = "6663ae0d-4f38-4533-a7fe-6c9fa780fa4e"
        active_agents = "8a2fc1e6-9d86-4dd2-ba63-adaafcacea2e"
        standby_agents = "1ccbab75-c513-465d-901a-4ebe62f99517"
        regex_mock.side_effect = [
            agents_to_distribute, active_agents, standby_agents]
        __main__.main(
            ["-d", agents_to_distribute, "-a", active_agents,
             "-s", standby_agents])
        distribution_mock.assert_called_once_with(
            conn_mock(), [agents_to_distribute], [active_agents], [standby_agents], set(), 10, True,
            {}, DEFAULT_POLL_INTERVAL_SECONDS, DEFAULT_POLL_TIMEOUT_SECONDS)

    def test_main_excluded_routers_merged_with_default(self, _, conn_mock, regex_mock, distribution_mock):
        agents_to_distribute = "6663ae0d-4f38-4533-a7fe-6c9fa780fa4e"
        active_agents = "8a2fc1e6-9d86-4dd2-ba63-adaafcacea2e"
        standby_agents = "1ccbab75-c513-465d-901a-4ebe62f99517"
        excluded_router = "69b2a1b6-328b-446a-a9e5-11ed42b3f038"
        regex_mock.side_effect = [
            agents_to_distribute, active_agents, standby_agents, excluded_router]
        __main__.main(
            ["-d", agents_to_distribute, "-a", active_agents,
             "-s", standby_agents, "-e", excluded_router])
        distribution_mock.assert_called_once_with(
            conn_mock(), [agents_to_distribute], [active_agents], [standby_agents], {excluded_router}, 10, True,
            {}, DEFAULT_POLL_INTERVAL_SECONDS, DEFAULT_POLL_TIMEOUT_SECONDS)

    def test_main_weights_file_and_poll_options(self, _, conn_mock, regex_mock, distribution_mock):
        agents_to_distribute = "6663ae0d-4f38-4533-a7fe-6c9fa780fa4e"
        active_agents = "8a2fc1e6-9d86-4dd2-ba63-adaafcacea2e"
        standby_agents = "1ccbab75-c513-465d-901a-4ebe62f99517"
        regex_mock.side_effect = [
            agents_to_distribute, active_agents, standby_agents]
        router_weights = {"router1": 42.0}
        with mock.patch('router_distribution.__main__.load_router_weights') as load_weights_mock:
            load_weights_mock.return_value = router_weights
            __main__.main(
                ["-d", agents_to_distribute, "-a", active_agents, "-s", standby_agents,
                 "-w", "weights.json", "--poll-interval", "1", "--poll-timeout", "5"])
            load_weights_mock.assert_called_once_with("weights.json")
        distribution_mock.assert_called_once_with(
            conn_mock(), [agents_to_distribute], [active_agents], [standby_agents], set(), 10, True,
            router_weights, 1, 5)

    def test_main_log_loop(self, log_mock, conn_mock, _, __):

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
