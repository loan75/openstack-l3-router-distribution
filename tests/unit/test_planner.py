import random
import sys
from collections import Counter
from unittest import TestCase

from router_distribution.agent_inventory import RouterSnapshot
from router_distribution.planner import plan_distribution


def snapshots(**agents):
    """Each router is hosted by an active agent, then by standby ones, e.g. r1="ab"."""
    return {router: RouterSnapshot(active, frozenset(standbys), "") for router, (active, *standbys) in agents.items()}


class TestPlanner(TestCase):

    def test_nothing_to_place(self):
        self.assertEqual(plan_distribution({}, {}, {"a": 3, "b": 0}), {})

    def test_routers_are_spread_evenly(self):
        routers = {f"r{i}": 1 for i in range(7)}
        plan = plan_distribution(routers, snapshots(**dict.fromkeys(routers, "a")), {"b": 0, "c": 0, "d": 0})
        self.assertEqual(sorted(Counter(plan.values()).values()), [2, 2, 3])

    def test_balanced_routers_do_not_move(self):
        for hosting, agents in (({"r1": "a", "r2": "a", "r3": "b"}, "ab"), ({"r1": "b", "r2": "b", "r3": "a"}, "ab"),
                                ({"r1": "a", "r2": "a", "r3": "b", "r4": "c"}, "abc")):
            with self.subTest(hosting):
                self.assertEqual(plan_distribution(dict.fromkeys(hosting, 1), snapshots(**hosting),
                                                   dict.fromkeys(agents, 0)), hosting)

    def test_marginal_gains_are_ignored(self):
        hosting = {"r1": "a", "r2": "a", "r3": "b", "r4": "b"}
        for usage, moved in ((0.04, False), (0.4, True)):
            plan = plan_distribution({"r1": 5, "r2": usage, "r3": 2.5, "r4": 2.5 - usage / 2}, snapshots(**hosting),
                                     {"a": 0, "b": 0})
            with self.subTest(usage):
                self.assertEqual(plan != hosting, moved)

    def test_the_excess_moves_with_few_routers(self):
        # "a" has 6 in excess: moving r2 is enough, there is no need to move the 6 small ones
        routers = {"r1": 8, "r2": 6, **{f"s{i}": 1 for i in range(6)}, "r3": 8}
        hosting = dict.fromkeys(routers, "a") | {"r3": "b"}
        plan = plan_distribution(routers, snapshots(**hosting), {"a": 0, "b": 0})
        self.assertEqual(plan, hosting | {"r2": "b"})

    def test_standby_agents_are_preferred(self):
        plan = plan_distribution({"r1": 1, "r2": 1, "r3": 1}, snapshots(r1="xc", r2="xb", r3="xy"),
                                 {"a": 0, "b": 0, "c": 0})
        self.assertEqual(plan, {"r1": "c", "r2": "b", "r3": "a"})
        # Even if there is a less used agent
        plan = plan_distribution({"r1": 1, "r2": 1, "r3": 1}, snapshots(r1="xb", r2="x", r3="x"), {"a": 0, "b": 1})
        self.assertEqual(plan, {"r1": "b", "r2": "a", "r3": "a"})

    def test_standby_agents_do_not_get_more_than_their_share(self):
        routers = {f"r{i}": 1 for i in range(6)}
        plan = plan_distribution(routers, snapshots(**dict.fromkeys(routers, "xa")), {"a": 0, "b": 0, "c": 0})
        self.assertEqual(Counter(plan.values()), {"a": 2, "b": 2, "c": 2})

    def test_big_router_gets_a_dedicated_agent(self):
        # Alone on "b", because there are fewer routers to move from there
        routers = {"big": 100, "r1": 1, "r2": 1, "r3": 1, "r4": 1}
        plan = plan_distribution(routers, snapshots(big="a", r1="a", r2="a", r3="a", r4="b"), {"a": 0, "b": 0})
        self.assertEqual(plan, {"big": "b", "r1": "a", "r2": "a", "r3": "a", "r4": "a"})
        # It stays there
        self.assertEqual(plan_distribution(routers, snapshots(**plan), {"a": 0, "b": 0}), plan)

    def test_usage_of_the_other_routers(self):
        routers = {"r1": 3, "r2": 2, "r3": 1}
        self.assertEqual(plan_distribution(routers, snapshots(r1="x", r2="x", r3="a"), {"a": 10, "b": 0}),
                         dict.fromkeys(routers, "b"))

    def test_routers_without_usage_are_spread_too(self):
        routers = {f"r{i}": 0 for i in range(4)}
        plan = plan_distribution(routers, snapshots(**dict.fromkeys(routers, "x")), {"a": 0, "b": 0})
        self.assertEqual(Counter(plan.values()), {"a": 2, "b": 2})

    def test_computation_errors(self):
        # "a" must not be seen as more used than "b"
        self.assertEqual(plan_distribution({"r": 0}, snapshots(r="a"), {"a": 1 + sys.float_info.epsilon, "b": 1}),
                         {"r": "a"})

    def test_random_clouds(self):
        rng = random.Random(0)
        for case in range(300):
            agents = [f"n{i}" for i in range(rng.randint(1, 8))]
            routers = {f"r{i}": rng.choice((0, 1, 0.1, 33.333, rng.lognormvariate(1, 1.5)))
                       for i in range(rng.randint(1, 60))}
            hosting = snapshots(**{router: rng.sample([*agents, "x", "y"], 3) for router in routers})
            agents_usage = {agent: rng.choice((0, 0, 0.1, rng.lognormvariate(3, 1))) for agent in agents}
            plan = plan_distribution(routers, hosting, agents_usage)
            with self.subTest(case):
                self.assertEqual(plan.keys(), routers.keys())
                self.assertLessEqual(set(plan.values()), set(agents))
                usage = Counter(agents_usage)
                for router, agent in plan.items():
                    usage[agent] += routers[router]
                # No agent has more than its share plus one router, unless nothing can be done about it
                fair_share = sum(usage.values()) / len(agents)
                biggest = max(routers.values())
                for agent in set(plan.values()):
                    self.assertLessEqual(usage[agent], max(fair_share * 1.05, agents_usage[agent]) + biggest + 1e-6)
                # Whatever the order of the input, the dry-run and the real run have the same plan
                shuffled = dict(rng.sample(list(routers.items()), len(routers)))
                self.assertEqual(plan_distribution(shuffled, hosting, agents_usage), plan)
