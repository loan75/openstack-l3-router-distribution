import argparse
import sys

from openstack import connect

from router_distribution import _log
from router_distribution.config import EXCLUDED_ROUTERS
from router_distribution.distribution import RouterDistribution
from router_distribution.exceptions import RouterException
from router_distribution.utils import uuid_regex_type


def main(argv=None):

    logger = _log.setup_logging("router_distribution")
    _log.enable_logging()

    parser = argparse.ArgumentParser(description="Distribute Openstack routers load on "
                                     "differents Openstack L3 agents.")

    parser.add_argument("-d", "--agents-to-distribute", dest="agents_to_distribute", required=True,
                        metavar="UUID", type=uuid_regex_type, nargs="+",
                        help="List of Openstack L3 agent UUID to retrieve hosted routers that will be distribute.")
    parser.add_argument("-a", "--active-agents", dest="active_agents", required=True,
                        metavar="UUID", type=uuid_regex_type, nargs="+",
                        help="List of Openstack L3 agent UUID that will be host active Openstack routers.")
    parser.add_argument("-s", "--standby-agents", dest="standby_agents", required=True,
                        metavar="UUID", type=uuid_regex_type, nargs="+",
                        help="List of Openstack L3 agent UUID that will be host standby Openstack routers.")
    parser.add_argument("-t", "--sleep-timer", dest="sleep_timer",
                        metavar="10", type=int, default=10,
                        help="Sleep periode between each router migration")
    parser.add_argument("-c", "--os-cloud", dest="cloud",
                        metavar="CLOUD", default=None,
                        help="Name of the cloud entry to use from clouds.yaml. If not set, connection settings "
                        "are read from the standard OS_* environment variables.")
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

    conn = connect(cloud=args.cloud)
    try:
        logger.info("Here the list of your l3 agents:")
        for agent in conn.network.agents(agent_type="l3 agent"):
            logger.info("ID: %s HOST: %s", agent.id, agent.host)

        logger.info(
            "Distribution will be performed on the agents: %s", args.agents_to_distribute)
        logger.info(
            "Openstack L3 agent that are candidate to receive active routers are: %s", args.active_agents)
        logger.info(
            "Openstack L3 agent that are candidate to receive standby routers are: %s", args.standby_agents)
        logger.info(
            "Sleep period between each router migration is configured to %s second(s)!", args.sleep_timer)

        distribution = RouterDistribution(
            conn, args.agents_to_distribute, args.active_agents, args.standby_agents,
            EXCLUDED_ROUTERS, args.sleep_timer, args.dry_run)
        distribution.run_distribution()
    except RouterException as error:
        logger.error("Router distribution failed: %s", error)
        sys.exit(1)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
