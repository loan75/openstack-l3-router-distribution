import json
import math
from argparse import ArgumentTypeError
from collections.abc import Iterable
from pathlib import Path
from statistics import fmean
from uuid import UUID

from openstack.network.v2.agent import RouterL3Agent

#: Type of the Openstack L3 agents, as Neutron stores it.
L3_AGENT_TYPE = "L3 agent"

#: Usage assumed for a router when no weight at all is configured, i.e. every
#: router is assumed to carry the same load and gets distributed round-robin.
DEFAULT_ROUTER_USAGE = 1.0


def get_active_agent(
    agents: Iterable[RouterL3Agent]
) -> str | None:
    """Retrieve the Openstack L3 agent that runs the active instance of a router.

    Args:
        agents (Iterable[RouterL3Agent]): every Openstack L3 agent hosting the router.

    Returns:
        str | None: UUID of the active agent, or None when Openstack doesn't report exactly one active
            agent or when this agent is dead: moving the router could then cut its traffic.
    """
    active_agents = [agent for agent in agents if agent.ha_state == "active"]
    if len(active_agents) == 1 and active_agents[0].is_alive:
        return active_agents[0].id
    return None


def describe_agents(
    agents: Iterable[RouterL3Agent]
) -> str:
    """Describe the state of a router on every Openstack L3 agent hosting it, for the logs.

    Args:
        agents (Iterable[RouterL3Agent]): every Openstack L3 agent hosting the router.

    Returns:
        str: e.g. "node1: active, node2: standby (dead agent)".
    """
    return ", ".join(
        f"{agent.host}: {agent.ha_state}{'' if agent.is_alive else ' (dead agent)'}"
        for agent in sorted(agents, key=lambda agent: agent.host)) or "not hosted on any agent"


def get_mean_usage(
    router_weights: dict[str, float]
) -> float:
    """Retrieve the mean usage across all configured router weights.

    Args:
        router_weights (dict[str, float]): mapping of Openstack router UUID to its usage weight.

    Returns:
        float: mean of the configured weights, rounded to 2 decimals. If no weight is configured
            at all, returns DEFAULT_ROUTER_USAGE so that unweighted routers still get distributed
            evenly instead of all being treated as zero load.
    """
    if not router_weights:
        return DEFAULT_ROUTER_USAGE
    return float(format(fmean(router_weights.values()), '.2f'))


def get_router_usage(
    router: str,
    router_weights: dict[str, float]
) -> float:
    """Retrieve the usage of a router.
    If the router doesn't have its usage specified in router_weights, it retrieves
    the mean usage based on all routers present in router_weights.

    Args:
        router (str): Id of the router that you want to retrieve the current usage of.
        router_weights (dict[str, float]): mapping of Openstack router UUID to its usage weight.

    Returns:
        float: usage of the router.
    """
    return router_weights.get(router, get_mean_usage(router_weights))


def load_router_weights(
    path: str
) -> dict[str, float]:
    """Load a mapping of Openstack router UUID to usage weight from a JSON file.

    The file is expected to contain a single JSON object, e.g.:
        {"f8e4ee12-e8c8-4d15-8c2b-70acf9b2d6fb": 10, "e320908a-b48a-456f-b91c-f7f6d0b9d758": 50}

    Args:
        path (str): path to the JSON weights file.

    Returns:
        dict[str, float]: mapping of Openstack router UUID to its usage weight.

    Raises:
        ArgumentTypeError: the file cannot be read, or doesn't contain a JSON object of
            router UUID to positive number.
    """
    try:
        content = Path(path).read_text()
    except OSError as error:
        raise ArgumentTypeError(f"Cannot read weights file {path}: {error}") from error

    try:
        data = json.loads(content)
    except json.JSONDecodeError as error:
        raise ArgumentTypeError(f"Weights file {path} is not valid JSON: {error}") from error

    if not isinstance(data, dict) or not all(
            isinstance(value, (int, float)) and math.isfinite(value) and value >= 0 for value in data.values()):
        raise ArgumentTypeError(
            f"Weights file {path} must contain a JSON object mapping router UUID to a positive number")

    return {router.lower(): float(weight) for router, weight in data.items()}


def non_negative_int_type(
    arg_value: str
) -> int:
    """Verify that the arg received is an integer greater than or equal to 0.

    Args:
        arg_value (str): input to check

    Returns:
        int: the input converted.

    Raises:
        ArgumentTypeError: if input isn't a non-negative integer.
    """
    if not arg_value.isdecimal():
        raise ArgumentTypeError("must be an integer greater than or equal to 0")
    return int(arg_value)


def positive_int_type(
    arg_value: str
) -> int:
    """Verify that the arg received is an integer greater than 0.

    Args:
        arg_value (str): input to check

    Returns:
        int: the input converted.

    Raises:
        ArgumentTypeError: if input isn't a positive integer.
    """
    if (value := non_negative_int_type(arg_value)) == 0:
        raise ArgumentTypeError("must be greater than 0")
    return value


def uuid_type(
    arg_value: str
) -> str:
    """Verify that the arg received is an UUID.

    Args:
        arg_value (str): input to check

    Returns:
        str: the UUID as Openstack writes it (lowercase), so that it can be compared with the API answers.

    Raises:
        ArgumentTypeError: if input isn't a UUID.
    """
    try:
        return str(UUID(arg_value))
    except ValueError as error:
        raise ArgumentTypeError("invalid value") from error
