# Openstack router distribution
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
usage: __main__.py [-h] -d UUID [UUID ...] -a UUID [UUID ...] -s UUID [UUID ...] [-t 10] [-c CLOUD] [--dry-run | --no-dry-run]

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
  --dry-run, --no-dry-run
                        dry-run to simulate the distribution process.no-dry-run will perform the distribution and move routers.

```

Authentication is handled by openstacksdk itself: either point `-c/--os-cloud` at an entry in your `clouds.yaml`, or export the standard `OS_*` environment variables (`OS_AUTH_URL`, `OS_PROJECT_NAME`, `OS_USERNAME`, `OS_PASSWORD`, `OS_USER_DOMAIN_NAME`, `OS_PROJECT_DOMAIN_NAME`, etc.) before running the script.

## Good practice

### Venv and poetry
On your VM, create a virtual env before installing poetry to work on the application

```
python3 -m venv ~/python3
. ~/python/bin/activate
pip install poetry
cd
git clone https://github.com/loan75/openstack-l3-router-distribution
cd openstack-router-distribution
poetry install
```

Poetry is a python packaging and dependancy management (https://python-poetry.org/)

### Formating your code
import are formated using isort and python code is using PEP8 style guide.
You can install these modules (isort and autopep8) on visual studio and then use this user settings to have auto formartting when you are working on the project:

```
{
    "[python]": {
        "editor.defaultFormatter": "ms-python.autopep8",
        "editor.codeActionsOnSave": {
            "source.organizeImports": true
        },
    },
    "editor.formatOnPaste": true,
    "editor.formatOnSave": true,
}
```