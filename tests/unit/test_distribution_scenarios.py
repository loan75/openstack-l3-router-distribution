"""Whole distributions, from the inventory to the final report, against a stateful fake of Neutron."""
import requests
from fake_neutron import FakeNeutronTestCase

from router_distribution.distribution import RouterDistribution
from router_distribution.exceptions import DistributionIncomplete, InvalidAgentError, NoTargetEvacuationFound


class TestDistributionScenarios(FakeNeutronTestCase):

    def build(self, distribute, active, standby, excluded=(), dry_run=False, weights=None, **kwargs):
        return RouterDistribution(self.conn, distribute, active, standby, set(excluded), 10, dry_run, weights, **kwargs)

    def test_switch_to_another_az(self):
        routers = [self.neutron.add_router(self.az1_n1, [self.az2_n1]) for _ in range(4)]
        self.build([self.az1_n1, self.az1_n2], [self.az2_n1, self.az2_n2],
                   [self.az1_n1, self.az1_n2]).run_distribution()
        actives = []
        for router in routers:
            placement = self.neutron.placement(router)
            actives += [host for host, state in placement.items() if state == "active"]
            self.assert_moved(router, {actives[-1]: "active", "az1-n1": "standby", "az1-n2": "standby"})
        self.assertCountEqual(actives, ["az2-n1", "az2-n1", "az2-n2", "az2-n2"])

        # Running it again has nothing to do, so it doesn't sleep either
        self.neutron.requests.clear()
        start = self.neutron.now
        self.build([self.az2_n1, self.az2_n2], [self.az2_n1, self.az2_n2],
                   [self.az1_n1, self.az1_n2]).run_distribution()
        self.assertEqual(self.neutron.writes, [])
        self.assertLess(self.neutron.now - start, 5)

    def test_dry_run(self):
        for _ in range(3):
            self.neutron.add_router(self.az1_n1, [self.az2_n1])
        self.build([self.az1_n1], [self.az2_n1, self.az2_n2], [self.az1_n1], dry_run=True).run_distribution()
        self.assertEqual(self.neutron.writes, [])

    def test_excluded_and_out_of_scope_routers_are_left_as_is(self):
        excluded = self.neutron.add_router(self.az2_n1, [self.az1_n1])
        out_of_scope = [self.neutron.add_router(self.az2_n1, [self.az2_n2]) for _ in range(2)]
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(3)]
        self.build([self.az1_n1], [self.az2_n1, self.az2_n2], [self.az1_n2], [excluded]).run_distribution()
        self.assert_moved(excluded, {"az2-n1": "active", "az1-n1": "standby"}, outage=0)
        for router in out_of_scope:
            self.assert_moved(router, {"az2-n1": "active", "az2-n2": "standby"}, outage=0)
        # Their usage is taken into account: az2-n1 already has 3 routers
        for router in routers:
            self.assert_moved(router, {"az2-n2": "active", "az1-n2": "standby"})

    def test_usage_of_the_routers_left_as_is(self):
        excluded = self.neutron.add_router(self.az2_n1, [self.az1_n1])
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(3)]
        weights = {excluded: 10, routers[0]: 3, routers[1]: 1, routers[2]: 1}
        self.build([self.az1_n1], [self.az2_n1, self.az2_n2], [self.az1_n1], [excluded],
                   weights=weights).run_distribution()
        # az2-n1 already has more than its share, and the first router doesn't need az2-n2 for itself
        self.assertEqual([self.neutron.active[router] for router in routers], [self.az2_n2] * 3)

    def test_out_of_scope_routers_are_not_evacuated(self):
        big = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        out_of_scope = [self.neutron.add_router(agent, [self.az1_n2]) for agent in (self.az2_n1, self.az2_n2)]
        self.build([self.az1_n1], [self.az2_n1, self.az2_n2], [self.az1_n2],
                   weights={big: 100, out_of_scope[0]: 2, out_of_scope[1]: 1}).run_distribution()
        self.assert_moved(big, {"az2-n2": "active", "az1-n2": "standby"})
        self.assert_moved(out_of_scope[0], {"az2-n1": "active", "az1-n2": "standby"}, outage=0)
        self.assert_moved(out_of_scope[1], {"az2-n2": "active", "az1-n2": "standby"}, outage=0)

    def test_overloaded_router_is_isolated(self):
        big = self.neutron.add_router(self.az2_n1, [self.az1_n1])
        small = [self.neutron.add_router(self.az2_n1, [self.az1_n1]) for _ in range(2)]
        weights = {big: 100, small[0]: 1, small[1]: 1}
        self.build([self.az2_n1], [self.az2_n1, self.az2_n2], [self.az1_n1], weights=weights).run_distribution()
        self.assertEqual(self.neutron.active[big], self.az2_n2)
        self.assertEqual([self.neutron.active[router] for router in small], [self.az2_n1] * 2)

        # It stays there the next time
        self.neutron.requests.clear()
        self.build([self.az2_n1, self.az2_n2], [self.az2_n1, self.az2_n2], [self.az1_n1],
                   weights=weights).run_distribution()
        self.assertEqual(self.neutron.writes, [])

    def test_weights_with_decimals_on_a_single_target(self):
        first, second = (self.neutron.add_router(agent, [self.az1_n2]) for agent in (self.az1_n1, self.az2_n1))
        for weights in ({first: 33.333, second: 1.0}, {first: 33.333, second: 0}, {first: 0.1, second: 0.2},
                        {first: 0, second: 0}):
            with self.subTest(weights), self.assertLogs("router_distribution") as logs:
                self.build([self.az1_n1], [self.az2_n1], [self.az1_n2], dry_run=True,
                           weights=weights).run_distribution()
            self.assertNotIn("have an overload usage", "".join(logs.output))

    def test_evacuate_without_other_target(self):
        self.neutron.add_router(self.az2_n1, [self.az1_n1])
        distribution = self.build([self.az2_n1], [self.az2_n1], [self.az1_n1])
        with self.assertRaises(NoTargetEvacuationFound):
            distribution.evacuate_agent(self.az2_n1)

    def test_evacuate_only_the_routers_to_distribute(self):
        excluded, router = (self.neutron.add_router(self.az2_n1, [self.az1_n1]) for _ in range(2))
        distribution = self.build([self.az2_n1], [self.az2_n1, self.az2_n2], [self.az1_n1], [excluded])
        distribution.evacuate_agent(self.az2_n1)
        self.assert_moved(excluded, {"az2-n1": "active", "az1-n1": "standby"}, outage=0)
        self.assert_moved(router, {"az2-n2": "active", "az1-n1": "standby"})

    def test_invalid_agents(self):
        self.neutron.add_router(self.az1_n1, [self.az1_n2])
        self.neutron.agents[self.az2_n2]["alive"] = False
        for agents in ((["typo"], [self.az2_n1], [self.az1_n2]), ([self.az1_n1], ["typo"], [self.az1_n2]),
                       ([self.az1_n1], [self.az2_n1], ["typo"]), ([self.az1_n1], [self.az2_n2], [self.az1_n2]),
                       ([self.az1_n1], [self.az2_n1], [self.az2_n2])):
            with self.subTest(agents), self.assertRaisesRegex(InvalidAgentError, "typo|az2-n2"):
                self.build(*agents, dry_run=True)

    def test_suspicious_input(self):
        self.neutron.add_router(self.az1_n1, [self.az2_n1])
        with self.assertLogs("router_distribution", "WARNING") as logs:
            self.build([self.az1_n1], [self.az2_n1], [self.az2_n1], ["typo"])
        self.assertIn("will have no standby at all", logs.output[0])
        self.assertIn("Excluded router typo", logs.output[1])

    def test_lost_az(self):
        router = self.neutron.add_router(self.az2_n1, [self.az1_n1])
        lost = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        self.neutron.states[lost, self.az1_n1] = "unknown"
        self.neutron.agents[self.az1_n1]["alive"] = self.neutron.agents[self.az1_n2]["alive"] = False
        targets = [self.az2_n1, self.az2_n2]
        with self.assertLogs("router_distribution", "WARNING") as logs, \
                self.assertRaisesRegex(DistributionIncomplete, "0 routers failed, 1 were skipped"):
            self.build([self.az1_n1, self.az1_n2], targets, targets).run_distribution()
        self.assert_moved(router, {"az2-n1": "active", "az2-n2": "standby"}, outage=0)
        self.assertEqual(self.neutron.placement(lost), {"az1-n1": "unknown", "az1-n2": "standby"})
        self.assertIn(f"SKIPPED: router {lost}", logs.output[-1])

    def test_failure_does_not_stop_the_distribution(self):
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(3)]
        self.neutron.broken.add((routers[1], self.az2_n1))
        with self.assertLogs("router_distribution", "WARNING") as logs, \
                self.assertRaisesRegex(DistributionIncomplete, "1 routers failed, 0 were skipped and 0 were not"):
            self.build([self.az1_n1], [self.az2_n1], [self.az1_n2]).run_distribution()
        self.assert_moved(routers[0], {"az2-n1": "active", "az1-n2": "standby"})
        self.assert_moved(routers[1], {"az1-n1": "active", "az1-n2": "standby"}, outage=0)
        self.assert_moved(routers[2], {"az2-n1": "active", "az1-n2": "standby"})
        self.assertIn(f"FAILED: router {routers[1]}", logs.output[-1])
        self.assertIn("Current state: az1-n1: active, az1-n2: standby", logs.output[-1])

    def test_failed_router_still_counts_where_it_is_active(self):
        routers = [self.neutron.add_router(self.az1_n1) for _ in range(2)]
        # The first router moves but its standby is never ready
        self.neutron.broken.add((routers[0], self.az1_n2))
        with self.assertRaisesRegex(DistributionIncomplete, "1 routers failed"):
            self.build([self.az1_n1], [self.az2_n1, self.az2_n2], [self.az1_n2]).run_distribution()
        self.assertCountEqual([self.neutron.active[router] for router in routers], [self.az2_n1, self.az2_n2])

    def test_failure_while_isolating_an_overloaded_router(self):
        big = self.neutron.add_router(self.az2_n1, [self.az1_n1])
        small = self.neutron.add_router(self.az2_n2, [self.az1_n1])
        other = self.neutron.add_router(self.az2_n1, [self.az1_n1])
        self.neutron.broken.add((small, self.az2_n1))
        with self.assertRaisesRegex(DistributionIncomplete, "1 routers failed, 0 were skipped and 0 were not"):
            self.build([self.az2_n1, self.az2_n2], [self.az2_n1, self.az2_n2], [self.az1_n1],
                       weights={big: 100, small: 1, other: 1}).run_distribution()
        self.assert_moved(small, {"az2-n2": "active", "az1-n1": "standby"}, outage=0)

    def test_too_many_failures(self):
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(5)]
        self.neutron.broken.update((router, self.az2_n1) for router in routers)
        for max_failures, message in ((2, "2 routers failed, 0 were skipped and 3 were not processed"),
                                      (0, "5 routers failed, 0 were skipped and 0 were not processed")):
            with self.subTest(max_failures), self.assertRaisesRegex(DistributionIncomplete, message):
                self.build([self.az1_n1], [self.az2_n1], [self.az1_n2],
                           max_failures=max_failures).run_distribution()
            for router in routers:
                self.assert_moved(router, {"az1-n1": "active", "az1-n2": "standby"}, outage=0)

    def test_router_deleted_during_the_distribution(self):
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(2)]
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2])
        self.neutron.delete_router(routers[0])
        distribution.run_distribution()
        self.assert_moved(routers[1], {"az2-n1": "active", "az1-n2": "standby"})

    def test_stop_request(self):
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(3)]
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2])

        def on_request(method, path):
            if method == "DELETE":
                distribution.request_stop()
        self.neutron.on_request = on_request
        with self.assertRaisesRegex(DistributionIncomplete, "0 routers failed, 0 were skipped and 2 were not"):
            distribution.run_distribution()
        # The current router is not left half migrated
        self.assert_moved(routers[0], {"az2-n1": "active", "az1-n2": "standby"})
        for router in routers[1:]:
            self.assert_moved(router, {"az1-n1": "active", "az1-n2": "standby"}, outage=0)

    def test_abort(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2])

        def on_request(method, path):
            if method == "POST":
                self.neutron.on_request = lambda method, path: None
                raise KeyboardInterrupt
        self.neutron.on_request = on_request
        with self.assertLogs("router_distribution", "WARNING") as logs, self.assertRaises(KeyboardInterrupt):
            distribution.run_distribution()
        self.assertIn(f"FAILED: router {router} (its migration was aborted)", logs.output[-1])

    def test_router_unhealthy_after_its_migration(self):
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(2)]
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2])

        def on_request(method, path):
            if method == "POST" and routers[0] not in path and self.neutron.active[routers[0]] == self.az2_n1:
                self.neutron.states[routers[0], self.az2_n1] = "standby"
        self.neutron.on_request = on_request
        with self.assertRaisesRegex(DistributionIncomplete, "1 routers failed"):
            distribution.run_distribution()

    def test_api_down_at_the_end(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2])

        def on_request(method, path):
            if path.startswith("/v2.0/agents?") and self.neutron.active[router] == self.az2_n1:
                return requests.exceptions.ConnectionError("down")
        self.neutron.on_request = on_request
        distribution.run_distribution()
        self.assert_moved(router, {"az2-n1": "active", "az1-n2": "standby"})
