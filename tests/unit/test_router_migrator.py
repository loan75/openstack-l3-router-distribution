import requests
from fake_neutron import FakeNeutronTestCase

from router_distribution.exceptions import NoActiveAgentFound, RouterMigrationError, RouterNotFound
from router_distribution.router_migrator import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    DEFAULT_POLL_TIMEOUT_SECONDS,
    DEFAULT_SETTLE_TIME_SECONDS,
    RouterMigrator,
)

FORBIDDEN = 403, {"NeutronError": {"type": "PolicyNotAuthorized", "message": "disallowed by policy", "detail": ""}}


class TestRouterMigrator(FakeNeutronTestCase):

    def setUp(self):
        super().setUp()
        self.migrator = RouterMigrator(self.conn, False)

    def fail_after(self, method, agent, duration, answer):
        """Make the API fail for some time once it has accepted a request about an agent."""
        start = []

        def on_request(current_method, path):
            if start and self.neutron.now < start[0] + duration:
                return answer
            if not start and current_method == method and agent in path:
                start.append(self.neutron.now)
            return None
        self.neutron.on_request = on_request

    def test_init(self):
        self.assertIs(self.migrator.conn, self.conn)
        self.assertFalse(self.migrator.dry_run)
        self.assertEqual(self.migrator._poll_interval, DEFAULT_POLL_INTERVAL_SECONDS)
        self.assertEqual(self.migrator._poll_timeout, DEFAULT_POLL_TIMEOUT_SECONDS)
        self.assertEqual(self.migrator._settle_time, DEFAULT_SETTLE_TIME_SECONDS)

    def test_dry_run(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        self.assertTrue(RouterMigrator(self.conn, True).migrate_router(router, self.az2_n1, [self.az2_n2]))
        self.assertEqual(self.neutron.requests, [])

    def test_target_is_already_standby(self):
        router = self.neutron.add_router(self.az1_n1, [self.az2_n1])
        self.assertTrue(self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1]))
        self.assert_moved(router, {"az2-n1": "active", "az1-n1": "standby"})
        # The standby on the target is ready: it must not be rebuilt
        self.assertEqual([method for method, _ in self.neutron.writes], ["DELETE", "POST"])

    def test_target_is_not_hosting_the_router(self):
        for poll_interval in (1, 10):
            with self.subTest(poll_interval):
                router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
                migrator = RouterMigrator(self.conn, False, poll_interval)
                self.assertTrue(migrator.migrate_router(router, self.az2_n1, [self.az1_n1, self.az2_n2]))
                self.assert_moved(router, {"az2-n1": "active", "az1-n1": "standby", "az2-n2": "standby"})

    def test_target_wins_over_the_other_standbys(self):
        # VRRP would elect az2-n2 if it was still there
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2, self.az2_n2])
        self.migrator.migrate_router(router, self.az1_n2, [self.az1_n1, self.az2_n2])
        self.assert_moved(router, {"az1-n2": "active", "az1-n1": "standby", "az2-n2": "standby"})

    def test_already_placed(self):
        router = self.neutron.add_router(self.az1_n1, [self.az2_n1])
        # The active agent can also be part of the standby ones
        self.assertFalse(self.migrator.migrate_router(router, self.az1_n1, [self.az1_n1, self.az2_n1]))
        self.assertEqual(self.neutron.writes, [])

    def test_only_standbys_change(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        self.assertTrue(self.migrator.migrate_router(router, self.az1_n1, [self.az2_n1]))
        self.assert_moved(router, {"az1-n1": "active", "az2-n1": "standby"}, outage=0)
        # The previous standby is only removed once the new one is ready
        self.assertEqual([method for method, _ in self.neutron.writes], ["POST", "DELETE"])

    def test_dead_standby_is_replaced(self):
        router = self.neutron.add_router(self.az2_n1, [self.az1_n1])
        self.neutron.agents[self.az1_n1]["alive"] = False
        with self.assertLogs("router_distribution", "WARNING") as logs:
            self.migrator.migrate_router(router, self.az2_n1, [self.az2_n2])
        self.assert_moved(router, {"az2-n1": "active", "az2-n2": "standby"}, outage=0)
        self.assertIn("Agent az1-n1 is dead", logs.output[0])

    def test_no_single_active_agent(self):
        no_active = self.neutron.add_router(None, [self.az1_n1, self.az1_n2])
        two_actives = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        self.neutron.states[two_actives, self.az1_n2] = "active"
        dead_active = self.neutron.add_router(self.az2_n2, [self.az1_n2])
        self.neutron.agents[self.az2_n2]["alive"] = False
        for router in (no_active, two_actives, dead_active):
            with self.subTest(self.neutron.placement(router)), self.assertRaises(NoActiveAgentFound):
                self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
        self.assertEqual(self.neutron.writes, [])

    def test_unusable_agents(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        self.neutron.agents[self.az2_n1]["alive"] = False
        self.neutron.agents[self.az2_n2]["admin_state_up"] = False
        for active, standby in ((self.az2_n1, self.az1_n2), (self.az1_n2, self.az2_n2), (self.az1_n2, "deleted")):
            with self.subTest(active=active, standby=standby), self.assertRaises(RouterMigrationError):
                self.migrator.migrate_router(router, active, [standby])
        self.assertEqual(self.neutron.writes, [])

    def test_target_is_never_ready(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        self.neutron.broken.add((router, self.az2_n1))
        with self.assertRaisesRegex(RouterMigrationError, "to be ready on agents"):
            self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
        self.assert_moved(router, {"az1-n1": "active", "az1-n2": "standby"}, outage=0)

    def test_target_dies_before_the_switch(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2, self.az2_n1])

        def on_request(method, path):
            if method == "DELETE":
                self.neutron.agents[self.az2_n1]["alive"] = False
        self.neutron.on_request = on_request
        with self.assertRaisesRegex(RouterMigrationError, "not ready anymore"):
            self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
        self.assert_moved(router, {"az1-n1": "active", "az1-n2": "standby", "az2-n1": "standby"}, outage=0)

    def test_active_moves_during_the_migration(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])

        def on_request(method, path):
            if method == "DELETE" and self.az1_n2 in path:
                self.neutron.states[router, self.az1_n1] = "standby"
                self.neutron.states[router, self.az2_n2] = "active"
        self.neutron.on_request = on_request
        with self.assertRaisesRegex(RouterMigrationError, "the active instance moved"):
            self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
        self.assertNotIn(("DELETE", f"/v2.0/agents/{self.az1_n1}/l3-routers/{router}"), self.neutron.writes)

    def test_target_becomes_active_by_itself(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2, self.az2_n1])

        def on_request(method, path):
            if method == "DELETE" and self.az1_n2 in path:
                self.neutron.active[router] = self.az2_n1
                self.neutron.states[router, self.az1_n1] = "standby"
                self.neutron.states[router, self.az2_n1] = "active"
        self.neutron.on_request = on_request
        self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
        self.assert_moved(router, {"az1-n1": "standby", "az2-n1": "active"}, outage=0)

    def test_target_never_becomes_active(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2, self.az2_n1])
        self.neutron._report_active = lambda router, agent: None
        with self.assertRaisesRegex(RouterMigrationError, "to be active on agent"):
            self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
        # The previous agents are back, and the target is kept: it may be the one that forwards the traffic
        self.assertEqual(self.neutron.placement(router).keys(), {"az1-n1", "az1-n2", "az2-n1"})

    def test_new_standby_is_never_ready(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        self.neutron.broken.add((router, self.az2_n2))
        with self.assertRaisesRegex(RouterMigrationError, "to be ready on agents"):
            self.migrator.migrate_router(router, self.az2_n1, [self.az2_n2])
        self.assert_moved(router, {"az2-n1": "active", "az1-n1": "standby", "az1-n2": "standby"})

    def test_http_error_is_reported(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        self.neutron.on_request = lambda method, path: FORBIDDEN if method == "POST" else None
        with self.assertRaisesRegex(RouterMigrationError, "disallowed by policy"):
            self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
        self.assert_moved(router, {"az1-n1": "active", "az1-n2": "standby"}, outage=0)

    def test_short_api_outage(self):
        for answer in (requests.exceptions.ConnectionError("down"), (502, "<html>Bad gateway</html>")):
            with self.subTest(answer):
                router = self.neutron.add_router(self.az1_n1, [self.az2_n1])
                self.fail_after("DELETE", self.az1_n1, 40, answer)
                self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
                self.assert_moved(router, {"az2-n1": "active", "az1-n1": "standby"})

    def test_long_api_outage(self):
        router = self.neutron.add_router(self.az1_n1, [self.az2_n1])
        self.fail_after("DELETE", self.az1_n1, 3600, requests.exceptions.ConnectionError("down"))
        with self.assertLogs("router_distribution", "ERROR") as logs, self.assertRaises(RouterMigrationError):
            self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
        self.assertIn("could not be restored", logs.output[0])

    def test_api_is_down_from_the_start(self):
        router = self.neutron.add_router(self.az1_n1, [self.az2_n1])
        self.neutron.on_request = lambda method, path: requests.exceptions.ConnectionError("down")
        with self.assertRaises(RouterMigrationError):
            self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
        self.assertEqual(self.neutron.writes, [])

    def test_router_deleted(self):
        with self.assertRaises(RouterNotFound):
            self.migrator.migrate_router("deleted", self.az2_n1, [self.az1_n1])

    def test_router_deleted_during_the_migration(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])

        def on_request(method, path):
            if method == "DELETE" and router in self.neutron.routers:
                self.neutron.delete_router(router)
        self.neutron.on_request = on_request
        with self.assertRaises(RouterNotFound):
            self.migrator.migrate_router(router, self.az2_n1, [self.az1_n1])
