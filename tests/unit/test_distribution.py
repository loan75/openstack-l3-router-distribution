"""Whole distributions, from the inventory to the final report, against a stateful fake of Neutron."""
import asyncio

import requests
from fake_neutron import FakeNeutronTestCase

from router_distribution.distribution import RouterDistribution
from router_distribution.exceptions import DistributionIncomplete, InvalidAgentError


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

    def test_dry_run_shows_the_plan(self):
        moved = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        new_standby = self.neutron.add_router(self.az2_n1, [self.az2_n2])
        self.neutron.add_router(self.az2_n2, [self.az1_n1])
        agents = [self.az1_n1, self.az2_n1, self.az2_n2], [self.az2_n1, self.az2_n2], [self.az1_n1]
        weights = {moved: 2, new_standby: 1}
        with self.assertLogs("router_distribution") as logs:
            self.build(*agents, dry_run=True, weights=weights).run_distribution()
        self.assertEqual(self.neutron.writes, [])
        output = "\n".join(logs.output)
        self.assertIn(f"Router {moved} (usage: 2): active on az2-n1, standby on az1-n1 "
                      "(now az1-n1: active, az1-n2: standby)", output)
        self.assertIn("3 routers to distribute: 1 will change of active agent, 1 only of standby agents and 1 are "
                      "already correctly placed", output)
        expected_state = logs.output[-1]
        self.assertIn(f"On az2-n1 ({self.az2_n1}) we got 2 active routers and 0 standby routers! The usage is 3.00",
                      expected_state)

        # The real run does what the dry-run announced
        with self.assertLogs("router_distribution") as logs:
            self.build(*agents, weights=weights).run_distribution()
        self.assertIn(expected_state, logs.output)

    def test_parallel_migrations(self):
        durations = {}
        for parallel in (1, 3):
            routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(6)]
            distribution = self.build([self.az1_n1], [self.az2_n1, self.az2_n2], [self.az1_n1], parallel=parallel)
            migrate_router, running, peak = distribution._router_migrator.migrate_router, set(), []

            async def spy(router, *args, migrate_router=migrate_router, running=running, peak=peak):
                running.add(router)
                peak.append(len(running))
                try:
                    return await migrate_router(router, *args)
                finally:
                    running.remove(router)
            distribution._router_migrator.migrate_router = spy
            start = self.neutron.now
            distribution.run_distribution()
            durations[parallel] = self.neutron.now - start
            self.assertEqual(max(peak), parallel)
            for router in routers:
                target = self.neutron.agents[self.neutron.active[router]]["host"]
                self.assert_moved(router, {target: "active", "az1-n1": "standby"})
                self.neutron.delete_router(router)
        self.assertLess(durations[3], durations[1] / 2)

    def test_throttle(self):
        for _ in range(4):
            self.neutron.add_router(self.az1_n1, [self.az1_n2])
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2])
        starts = []

        async def migrate_router(*args):
            starts.append(self.neutron.now)
            if len(starts) == 3:
                asyncio.get_running_loop().call_later(4, distribution.request_stop)
            return len(starts) != 2  # nothing to do for the second one
        distribution._router_migrator.migrate_router = migrate_router
        with self.assertRaisesRegex(DistributionIncomplete, "1 were not processed"):
            distribution.run_distribution()
        self.assertAlmostEqual(starts[1] - starts[0], 10)
        self.assertAlmostEqual(starts[2] - starts[1], 0)
        self.assertLess(self.neutron.now - starts[2], 6)

    def test_correctly_placed_routers_are_not_checked_again(self):
        for _ in range(3):
            self.neutron.add_router(self.az2_n1, [self.az1_n1])
        self.build([self.az2_n1], [self.az2_n1], [self.az1_n1]).run_distribution()
        # Only the inventories: agents, routers, and the agents of each router
        self.assertEqual(sum("/v2.0/" in path for _, path in self.neutron.requests), 2 * (2 + 3))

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
        routers.sort(key=lambda router: self.neutron.active[router] != self.az2_n1)
        self.assert_moved(routers[0], {"az2-n1": "active", "az1-n2": "standby"})
        for router in routers[1:]:
            self.assert_moved(router, {"az1-n1": "active", "az1-n2": "standby"}, outage=0)

    def test_stop_request_with_parallel_migrations(self):
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(5)]
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2], parallel=2)
        self.neutron.on_request = lambda method, path: distribution.request_stop() if method == "DELETE" else None
        with self.assertRaisesRegex(DistributionIncomplete, "0 routers failed, 0 were skipped and 3 were not"):
            distribution.run_distribution()
        self.assertCountEqual([self.neutron.active[router] for router in routers],
                              [self.az2_n1] * 2 + [self.az1_n1] * 3)
        for router in routers:
            self.assertEqual(len(self.neutron.placement(router)), 2)

    def test_abort_with_parallel_migrations(self):
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(3)]
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2], parallel=2)

        def on_request(method, path):
            if method == "DELETE":
                self.neutron.on_request = lambda method, path: None
                raise KeyboardInterrupt
        self.neutron.on_request = on_request
        with self.assertLogs("router_distribution", "WARNING") as logs, self.assertRaises(KeyboardInterrupt):
            distribution.run_distribution()
        # Nothing is written after the abort, neither for the other migration in progress
        self.assertEqual([method for method, _ in self.neutron.writes], ["POST", "POST", "DELETE"])
        output = "\n".join(logs.output)
        self.assertEqual(output.count("(its migration was aborted). "
                                      "Current state: az1-n1: active, az1-n2: standby, az2-n1: standby"), 2)
        self.assertEqual(output.count("NOT PROCESSED"), 1)
        for router in routers:
            self.assertEqual(self.neutron.active[router], self.az1_n1)

    def test_bug_with_parallel_migrations(self):
        routers = [self.neutron.add_router(self.az1_n1, [self.az1_n2]) for _ in range(3)]
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2], parallel=2)
        migrate_router = distribution._router_migrator.migrate_router
        migrated = []

        async def buggy(router, *args):
            migrated.append(router)
            if len(migrated) == 2:
                await asyncio.sleep(1)
                raise ValueError("bug")
            return await migrate_router(router, *args)
        distribution._router_migrator.migrate_router = buggy
        with self.assertRaisesRegex(ValueError, "bug"):
            distribution.run_distribution()
        # The other migration in progress is not left half done, and no other one starts
        self.assert_moved(migrated[0], {"az2-n1": "active", "az1-n2": "standby"})
        self.assertEqual(len(migrated), 2)
        self.assertEqual(sum(self.neutron.active[router] == self.az1_n1 for router in routers), 2)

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

    def test_final_state_is_checked(self):
        moved, already_placed, untouched = (
            self.neutron.add_router(agent, [self.az1_n2]) for agent in (self.az1_n1, self.az2_n1, self.az2_n1))
        distribution = self.build([self.az1_n1, self.az2_n1], [self.az2_n1], [self.az1_n2])

        def on_request(method, path):
            # Another failover happens before the final inventory
            if path == "/v2.0/routers":
                for router in (moved, already_placed):
                    self.neutron.states[router, self.az2_n1] = "standby"
                    self.neutron.states[router, self.az1_n2] = "active"
        self.neutron.on_request = on_request
        with self.assertLogs("router_distribution", "WARNING") as logs, \
                self.assertRaisesRegex(DistributionIncomplete, "2 routers failed"):
            distribution.run_distribution()
        output = "\n".join(logs.output)
        for router in (moved, already_placed):
            self.assertIn(f"FAILED: router {router} (it's not active on agent {self.az2_n1} at the end). "
                          "Current state: az1-n2: active, az2-n1: standby", output)
        self.assertNotIn(untouched, output)

    def test_api_down_at_the_end(self):
        router = self.neutron.add_router(self.az1_n1, [self.az1_n2])
        distribution = self.build([self.az1_n1], [self.az2_n1], [self.az1_n2])

        def on_request(method, path):
            if path.startswith("/v2.0/agents?") and self.neutron.active[router] == self.az2_n1:
                return requests.exceptions.ConnectionError("down")
        self.neutron.on_request = on_request
        distribution.run_distribution()
        self.assert_moved(router, {"az2-n1": "active", "az1-n2": "standby"})
