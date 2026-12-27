import argparse
import signal
import sys
from contextlib import closing

from openstack import connect

from router_distribution import _log
from router_distribution.config import DEFAULT_EXCLUDED_ROUTERS
from router_distribution.distribution import DEFAULT_MAX_FAILURES, DEFAULT_PARALLEL_MIGRATIONS, RouterDistribution
from router_distribution.exceptions import OPENSTACK_ERRORS, RouterException
from router_distribution.router_migrator import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    DEFAULT_POLL_TIMEOUT_SECONDS,
    DEFAULT_SETTLE_TIME_SECONDS,
)
from router_distribution.utils import (
    L3_AGENT_TYPE,
    load_router_weights,
    non_negative_int_type,
    positive_int_type,
    uuid_type,
)

#: Maximum time to wait for the answer of an API request, unless api_timeout is set in clouds.yaml (seconds).
#: openstacksdk waits forever by default: a silently dropped connection would hang the script.
API_TIMEOUT_SECONDS = 120


def run_until_stopped(distribution, logger):
    """Run the distribution. The first Ctrl-C (or SIGTERM) lets it finish the migrations in progress, so that no
    router is left half migrated. The second one aborts it immediately.
    """
    def stop(signum, _):
        logger.warning("Stop requested: the migrations in progress will be finished first. "
                       "Press Ctrl-C again to abort them immediately (routers can be left without standby).")
        distribution.request_stop()
        signal.signal(signum, signal.default_int_handler)

    previous_handlers = {signum: signal.signal(signum, stop) for signum in (signal.SIGINT, signal.SIGTERM)}
    try:
        distribution.run_distribution()
    finally:
        for signum, handler in previous_handlers.items():
            signal.signal(signum, handler)


def main(argv=None):

    logger = _log.setup_logging("router_distribution")
    _log.enable_logging()

    parser = argparse.ArgumentParser(description="Distribute Openstack routers load on "
                                     "differents Openstack L3 agents.")

    parser.add_argument("-d", "--agents-to-distribute", dest="agents_to_distribute", required=True,
                        metavar="UUID", type=uuid_type, nargs="+",
                        help="List of Openstack L3 agent UUID to retrieve hosted routers that will be distribute.")
    parser.add_argument("-a", "--active-agents", dest="active_agents", required=True,
                        metavar="UUID", type=uuid_type, nargs="+",
                        help="List of Openstack L3 agent UUID that will be host active Openstack routers.")
    parser.add_argument("-s", "--standby-agents", dest="standby_agents", required=True,
                        metavar="UUID", type=uuid_type, nargs="+",
                        help="List of Openstack L3 agent UUID that will be host standby Openstack routers.")
    parser.add_argument("-t", "--sleep-timer", dest="sleep_timer",
                        metavar="10", type=non_negative_int_type, default=10,
                        help="Sleep periode between each router migration")
    parser.add_argument("-p", "--parallel", dest="parallel",
                        metavar=str(DEFAULT_PARALLEL_MIGRATIONS), type=positive_int_type,
                        default=DEFAULT_PARALLEL_MIGRATIONS,
                        help="Number of routers migrated at the same time.")
    parser.add_argument("-c", "--os-cloud", dest="cloud",
                        metavar="CLOUD", default=None,
                        help="Name of the cloud entry to use from clouds.yaml. If not set, connection settings "
                        "are read from the standard OS_* environment variables.")
    parser.add_argument("-e", "--excluded-routers", dest="excluded_routers",
                        metavar="UUID", type=uuid_type, nargs="+", default=[],
                        help="List of Openstack router UUID to never move, in addition to any configured "
                        "in router_distribution.config.DEFAULT_EXCLUDED_ROUTERS.")
    parser.add_argument("-w", "--weights-file", dest="router_weights",
                        metavar="PATH", type=load_router_weights, default={},
                        help="Path to a JSON file mapping Openstack router UUID to a usage weight, e.g. "
                        '{"<router UUID>": 10}. Routers missing from the file fall back to the mean of '
                        "the configured weights. If this option is omitted, every router is assumed to "
                        "carry the same load.")
    parser.add_argument("--poll-interval", dest="poll_interval",
                        metavar=str(DEFAULT_POLL_INTERVAL_SECONDS), type=non_negative_int_type,
                        default=DEFAULT_POLL_INTERVAL_SECONDS,
                        help="Delay between two checks of a router/agent state during a migration (seconds).")
    parser.add_argument("--poll-timeout", dest="poll_timeout",
                        metavar=str(DEFAULT_POLL_TIMEOUT_SECONDS), type=non_negative_int_type,
                        default=DEFAULT_POLL_TIMEOUT_SECONDS,
                        help="Maximum time to wait for a router/agent state transition to complete during "
                        "a migration (seconds). Increase it on clouds where L3 HA convergence is slow.")
    parser.add_argument("--settle-time", dest="settle_time",
                        metavar=str(DEFAULT_SETTLE_TIME_SECONDS), type=non_negative_int_type,
                        default=DEFAULT_SETTLE_TIME_SECONDS,
                        help="Time left to the L3 agents to start keepalived on the target agent and stop it on "
                        "the other standby agents, right before switching the active one (seconds). Increase "
                        "it if your L3 agents are slow to process router updates.")
    parser.add_argument("--max-failures", dest="max_failures",
                        metavar=str(DEFAULT_MAX_FAILURES), type=non_negative_int_type,
                        default=DEFAULT_MAX_FAILURES,
                        help="Stop the distribution once this number of router migrations have failed "
                        "(0: never stop).")
    parser.add_argument("--dry-run", dest="dry_run",
                        action=argparse.BooleanOptionalAction, default=True,
                        help="dry-run to simulate the distribution process."
                        "no-dry-run will perform the distribution and move routers.")

    args = parser.parse_args(argv)

    logger.info(
        "This script will distribute the load of the routers in HA mode on your l3 agent!")
    logger.info(
        "As an input you need to provide the list of the l3 agents that you want to distribute "
        "(agents_to_distribute), \nthe l3 agents that will be candidates as an active "
        "host (active_agents) and the l3 agents that will be candidates as a standby host (standby_agents).")
    logger.info("The script will then select ALL the routers hosted the list agents_to_distribute,\n"
                "distribute the active router on the list active_agents and extend all the router in "
                "standby mode on the list standby_agents!")

    if args.dry_run:
        logger.warning("Running in DRYRUN MODE!")
    else:
        logger.warning(
            "/!\\ Not running in DRYRUN. Routers will be distributed and moved /!\\")

    excluded_routers = DEFAULT_EXCLUDED_ROUTERS | set(args.excluded_routers)

    try:
        with closing(connect(cloud=args.cloud)) as conn:
            if conn.session.timeout is None:
                conn.session.timeout = API_TIMEOUT_SECONDS

            logger.info("Here the list of your l3 agents:")
            for agent in conn.network.agents(agent_type=L3_AGENT_TYPE):
                logger.info("ID: %s HOST: %s", agent.id, agent.host)

            logger.info(
                "Distribution will be performed on the agents: %s", args.agents_to_distribute)
            logger.info(
                "Openstack L3 agent that are candidate to receive active routers are: %s", args.active_agents)
            logger.info(
                "Openstack L3 agent that are candidate to receive standby routers are: %s", args.standby_agents)
            logger.info(
                "Sleep period between each router migration is configured to %s second(s)!", args.sleep_timer)
            logger.info(
                "Routers excluded from the distribution: %s", excluded_routers)

            distribution = RouterDistribution(
                conn, args.agents_to_distribute, args.active_agents, args.standby_agents,
                excluded_routers, args.sleep_timer, args.dry_run, args.router_weights,
                args.poll_interval, args.poll_timeout, args.settle_time, args.max_failures, args.parallel)
            run_until_stopped(distribution, logger)
    except (RouterException, *OPENSTACK_ERRORS) as error:
        logger.error("Router distribution failed: %s", error)
        sys.exit(1)
    except KeyboardInterrupt:
        logger.error("Router distribution aborted!")
        sys.exit(130)


if __name__ == "__main__":
    main()
