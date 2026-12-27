# Openstack router distribution

[![CI](https://github.com/loan75/openstack-l3-router-distribution/actions/workflows/ci.yml/badge.svg)](https://github.com/loan75/openstack-l3-router-distribution/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)

This script will distribute the load of the routers in HA mode on your l3 agent!
As an input you need to provide the list of the l3 agents that you want to distribute (agents_to_distribute),
the l3 agents that will be candidates as an active host (active_agents) and the l3 agents that will be candidates as a standby host (standby_agents).
The script will then select ALL the routers hosted the list agents_to_distribute,
distribute the active router on the list active_agents and extend all the router in standby mode on the list standby_agents!

# How to run the distribution
To run the distribution your can install the lib router_distribution or just call the module directly with python.
Here the argument needed to perform the distribution:

```
python -m router_distribution --help
usage: __main__.py [-h] -d UUID [UUID ...] -a UUID [UUID ...] -s UUID [UUID ...] [-t 10] [-p 1] [-c CLOUD]
                    [-e UUID [UUID ...]] [-w PATH] [--poll-interval 5] [--poll-timeout 60]
                    [--settle-time 10] [--max-failures 3] [--dry-run | --no-dry-run]

Distribute Openstack routers load on differents Openstack L3 agents.

options:
  -h, --help            show this help message and exit
  -d UUID [UUID ...], --agents-to-distribute UUID [UUID ...]
                        List of Openstack L3 agent UUID to retrieve hosted routers that will be distribute.
  -a UUID [UUID ...], --active-agents UUID [UUID ...]
                        List of Openstack L3 agent UUID that will be host active Openstack routers.
  -s UUID [UUID ...], --standby-agents UUID [UUID ...]
                        List of Openstack L3 agent UUID that will be host standby Openstack routers.
  -t 10, --sleep-timer 10
                        Sleep periode between each router migration
  -p 1, --parallel 1    Number of routers migrated at the same time.
  -c CLOUD, --os-cloud CLOUD
                        Name of the cloud entry to use from clouds.yaml. If not set, connection settings are read
                        from the standard OS_* environment variables.
  -e UUID [UUID ...], --excluded-routers UUID [UUID ...]
                        List of Openstack router UUID to never move, in addition to any configured in
                        router_distribution.config.DEFAULT_EXCLUDED_ROUTERS.
  -w PATH, --weights-file PATH
                        Path to a JSON file mapping Openstack router UUID to a usage weight, e.g.
                        {"<router UUID>": 10}. Routers missing from the file fall back to the mean of the
                        configured weights. If omitted, every router is assumed to carry the same load.
  --poll-interval 5     Delay between two checks of a router/agent state during a migration (seconds).
  --poll-timeout 60     Maximum time to wait for a router/agent state transition to complete during a
                        migration (seconds). Increase it on clouds where L3 HA convergence is slow.
  --settle-time 10      Time left to the L3 agents to start keepalived on the target agent and stop it on the
                        other standby agents, right before switching the active one (seconds). Increase it if
                        your L3 agents are slow to process router updates.
  --max-failures 3      Stop the distribution once this number of router migrations have failed (0: never stop).
  --dry-run, --no-dry-run
                        dry-run to simulate the distribution process.no-dry-run will perform the distribution and move routers.

```

Authentication is handled by openstacksdk itself: either point `-c/--os-cloud` at an entry in your `clouds.yaml`, or export the standard `OS_*` environment variables (`OS_AUTH_URL`, `OS_PROJECT_NAME`, `OS_USERNAME`, `OS_PASSWORD`, `OS_USER_DOMAIN_NAME`, `OS_PROJECT_DOMAIN_NAME`, etc.) before running the script.

## How the routers are distributed

The whole plan is computed before anything is moved. `--dry-run` shows it, router by router, with the expected state of
each agent. The same cloud always gives the same plan.

- The usage of each target agent includes the routers that the script doesn't move.
- A router stays where it is active, unless its agent exceeds its fair share by more than 5 %: each move briefly cuts
  the traffic of a router, that's not worth it for a marginal gain.
- A router that must move goes to one of its standby agents if there is room for it, else to the least used agent.
- A router that exceeds the fair share of an agent by itself gets a dedicated agent.

After the last migration, the script compares the plan with the state reported by Openstack.

## How a router is moved

Openstack (ML2/OVS) has no API to choose which L3 agent is active: VRRP elects it. For each router the script:

1. checks that it has exactly one alive active agent, and that all its future agents are alive and enabled.
   Otherwise nothing is changed;
2. adds the router to the target agent if needed, and waits for its HA port to be `ACTIVE` there. The HA state
   can't be used for this: Openstack reports `standby` before the agent has built anything;
3. removes the other standby agents, so that the target is the only candidate, then waits for `--settle-time`;
4. removes the active agent: the target takes over;
5. adds the missing standby agents, waits for them to be ready and only then removes the unwanted ones.

The router has no redundancy between steps 3 and 5. If a step fails, the router gets its previous agents back.

A few things to know about the agents given as input:

- `-s` should contain at least `max_l3_agents_per_router - 1` agents (2 with the default Neutron configuration), not
  counting the active one. Otherwise Neutron adds standby agents of its choice the next time the router is updated.
- Don't disable an agent (`admin_state_up=False`) before moving its routers away: Neutron doesn't report them as
  active anymore, so the script skips them.
- When an agent hosting a router is dead, the script can't stop the router there. Make sure that its host is really
  down, otherwise the router can end up active twice.

## When something goes wrong

- Typos: the script refuses to start if an agent doesn't exist, or if a target agent (`-a`, `-s`) is dead or disabled.
  `--dry-run` does the same checks.
- API errors: when the Openstack API is unreachable or returns a server error, requests are retried for up to
  `--poll-timeout` seconds.
- Failed migrations: the script reports the failure and goes on with the other routers, until `--max-failures`.
- Ctrl-C (or `SIGTERM`): the script finishes the migrations in progress then stops. A second one aborts immediately,
  and can leave these routers without standby.

The final report lists every router that failed, was skipped (no single active agent) or was not processed. The exit
code is 0 only if there is none. Excluded, non-HA and administratively down routers are left as is and not reported:
check them before stopping a node.

## Migrating several routers at the same time

By default the routers are migrated one by one. `-p/--parallel` sets how many of them are migrated at the same time:
a migration mostly consists in waiting for the L3 agents, so the total duration is almost divided by this number.
The traffic of a router isn't cut for longer, but several routers can be cut at the same moment.

Start with a small value, e.g. `--parallel 4`. If migrations fail because an agent isn't ready in time, reduce it or
increase `--poll-timeout`. The API requests are still sent one at a time: the faster your API answers, the more high
values are useful.

## The `--sleep-timer` throttle

`-t/--sleep-timer` throttles how fast the script issues *real* migrations, so Openstack L3 agents aren't
hit with a burst of concurrent VRRP re-elections. It only applies after a migration that actually changed
something in Openstack: a router that's already correctly placed (active on the right agent, standby on
the right agents) needs no change, so it needs no wait either. In practice this means re-running the
script against a fleet that's already correctly distributed is fast regardless of `--sleep-timer` or how
many routers you have - the throttle only kicks in for routers that are actually being moved. `--dry-run`
never sleeps at all, since it never touches real infrastructure. With `--parallel`, it applies to each of the
migrations in progress: the next router starts once the previous one is over and the delay has expired.

## Router weights

By default every router is assumed to carry the same load, so routers are distributed evenly by count.
If you have real usage data (bandwidth, connection count, floating IP count, ...) per router, pass
`-w/--weights-file` with a JSON file such as:

```json
{
    "f8e4ee12-e8c8-4d15-8c2b-70acf9b2d6fb": 10,
    "e320908a-b48a-456f-b91c-f7f6d0b9d758": 50
}
```

Weights can't be negative. Routers not listed in the file fall back to the mean of the configured weights. This keeps the tool
usable without forking it: point it at whatever weight data your monitoring stack produces, wherever
that data lives.

## Disclaimer

This tool moves production Openstack routers between L3 agents. Always run with `--dry-run` (the
default) first to review the planned moves before passing `--no-dry-run`, and test against a
non-production environment before trusting it against production. It is provided "as is", without
warranty of any kind - see [LICENSE](LICENSE).

## Development

```
poetry install --with dev
poetry run pytest --cov=router_distribution --cov-fail-under=90
poetry run ruff check .
```

`pre-commit install` sets up local git hooks that run the same `ruff` checks before each commit -
the same checks CI runs on every push and pull request, so failures show up locally first.

## Contributing

Issues and pull requests are welcome at https://github.com/loan75/openstack-l3-router-distribution.

## License

This project is licensed under the [Apache License 2.0](LICENSE) - free to use, modify, and
distribute (including for commercial use), privately or as part of another project, with no
requirement to open-source your own changes. See the [LICENSE](LICENSE) file for the full text.