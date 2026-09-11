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
usage: __main__.py [-h] -d UUID [UUID ...] -a UUID [UUID ...] -s UUID [UUID ...] [-t 10] [-c CLOUD]
                    [-e UUID [UUID ...]] [-w PATH] [--poll-interval 10] [--poll-timeout 60]
                    [--dry-run | --no-dry-run]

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
  --poll-interval 10    Delay between two checks of a router/agent state during a migration (seconds).
  --poll-timeout 60     Maximum time to wait for a router/agent state transition to complete during a
                        migration (seconds). Increase it on clouds where L3 HA convergence is slow.
  --dry-run, --no-dry-run
                        dry-run to simulate the distribution process.no-dry-run will perform the distribution and move routers.

```

Authentication is handled by openstacksdk itself: either point `-c/--os-cloud` at an entry in your `clouds.yaml`, or export the standard `OS_*` environment variables (`OS_AUTH_URL`, `OS_PROJECT_NAME`, `OS_USERNAME`, `OS_PASSWORD`, `OS_USER_DOMAIN_NAME`, `OS_PROJECT_DOMAIN_NAME`, etc.) before running the script.

## The `--sleep-timer` throttle

`-t/--sleep-timer` throttles how fast the script issues *real* migrations, so Openstack L3 agents aren't
hit with a burst of concurrent VRRP re-elections. It only applies after a migration that actually changed
something in Openstack: a router that's already correctly placed (active on the right agent, standby on
the right agents) needs no API call, so it needs no wait either. In practice this means re-running the
script against a fleet that's already correctly distributed is fast regardless of `--sleep-timer` or how
many routers you have - the throttle only kicks in for routers that are actually being moved. `--dry-run`
never sleeps at all, since it never touches real infrastructure.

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

Routers not listed in the file fall back to the mean of the configured weights. This keeps the tool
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