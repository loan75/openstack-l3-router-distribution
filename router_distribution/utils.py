import re
from argparse import ArgumentTypeError
from statistics import fmean

from router_distribution.config import ROUTER_WEIGHT


def get_mean_usage(
) -> float:
    """Retrieve the mean usage of a router.

    Returns:
        float: mean usage of the router.
    """
    return float(format(fmean(ROUTER_WEIGHT.values()), '.2f')) if ROUTER_WEIGHT.values() else 0.0


def get_router_usage(
    router: str
) -> float:
    """Retrieve the usage of a router.
    If the router doesn't have its usage specify in the set, it retrieve
    the mean usage based on all router in the global variable ROUTER_WEIGHT.

    Args:
        router (str): Id of the router that you want to retrieve it current usage.

    Returns:
        float: usage of the router.
    """
    return ROUTER_WEIGHT.get(router, get_mean_usage())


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
