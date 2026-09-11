import json
import re
from argparse import ArgumentTypeError
from pathlib import Path
from statistics import fmean

#: Usage assumed for a router when no weight at all is configured, i.e. every
#: router is assumed to carry the same load and gets distributed round-robin.
DEFAULT_ROUTER_USAGE = 1.0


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
            router UUID to number.
    """
    try:
        content = Path(path).read_text()
    except OSError as error:
        raise ArgumentTypeError(f"Cannot read weights file {path}: {error}") from error

    try:
        data = json.loads(content)
    except json.JSONDecodeError as error:
        raise ArgumentTypeError(f"Weights file {path} is not valid JSON: {error}") from error

    if not isinstance(data, dict) or not all(isinstance(value, (int, float)) for value in data.values()):
        raise ArgumentTypeError(
            f"Weights file {path} must contain a JSON object mapping router UUID to a number")

    return {str(router): float(weight) for router, weight in data.items()}


def uuid_regex_type(
    arg_value: str
) -> str:
    """Verify that the arg received is an UUID4 format.

    Args:
        arg_value (str): input to check

    Returns:
        str: return input if correct.

    Raises:
        ArgumentTypeError: if input doesn't match the regex of a UUID4.
    """
    pat = re.compile(r"^[a-f0-9A-F\-]{36}$")
    if not pat.match(arg_value):
        raise ArgumentTypeError("invalid value")
    return arg_value
