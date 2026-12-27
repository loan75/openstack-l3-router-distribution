"""Stateful fake of the Neutron API and of the L3 agents behind it, on a virtual clock.

It answers at the HTTP level, so that the tests run the real openstacksdk. The L3 agents behave like the
real ones on what matters to move a router safely:
- the HA state is "standby" as soon as a router is scheduled, long before the agent has built it;
- keepalived only starts once the HA port is ACTIVE, and the HA port stays ACTIVE when an agent dies;
- when the active instance stops, VRRP elects the running instance with the highest IP (here: highest host name),
  and Neutron only knows it a few seconds later.
"""
import heapq
import itertools
import json
import re
import selectors
import threading
from collections import Counter
from unittest import TestCase, mock
from uuid import uuid4

import requests
from keystoneauth1 import session, token_endpoint
from openstack.connection import Connection

API_LATENCY = 0.1
PORT_ACTIVE_DELAY = 12
KEEPALIVED_START_DELAY = 5
STOP_DELAY = 1
FAILOVER_DELAY = 2
COLD_ELECTION_DELAY = 8
STATE_REPORT_DELAY = 3


class FakeNeutron(requests.adapters.BaseAdapter):

    def __init__(self):
        super().__init__()
        self.now = 1000.0
        self._events, self._count = [], itertools.count()
        self.agents = {}
        self.routers = {}
        self.ports = {}  # (router, agent): HA port status, only while the router is scheduled on the agent
        self.states = {}  # (router, agent): HA state known by Neutron
        self.running = {}  # router: agents where keepalived is running
        self.active = {}  # router: agent where the router is really active
        self.down_since = {}
        self.outage = Counter()  # router: seconds without any active instance
        self.broken = set()  # (router, agent) that the agent never manages to build
        self.requests = []
        self.lock = threading.Lock()  # the inventory is loaded by several threads
        self.on_request = lambda method, path: None  # can return (status, body) or an exception to raise

    # Virtual clock

    def time(self):
        return self.now

    def sleep(self, seconds):
        end = self.now + seconds
        while self._events and self._events[0][0] <= end:
            self.now, _, event = heapq.heappop(self._events)
            event()
        self.now = end

    def select(self, timeout=None):
        """Replace the wait of the asyncio event loop. Nothing but the clock can wake it up."""
        assert timeout is not None, "deadlock"
        self.sleep(timeout)
        return []

    def _after(self, delay, event):
        heapq.heappush(self._events, (self.now + delay, next(self._count), event))

    # State of the cloud

    def add_agent(self, host, alive=True, admin_state_up=True):
        agent = str(uuid4())
        self.agents[agent] = {"id": agent, "host": host, "agent_type": "L3 agent", "alive": alive,
                              "admin_state_up": admin_state_up}
        return agent

    def add_router(self, active=None, standbys=(), ha=True, admin_state_up=True):
        router = str(uuid4())
        self.routers[router] = {"id": router, "ha": ha, "admin_state_up": admin_state_up}
        hosts = [active, *standbys] if active else list(standbys)
        for agent in hosts:
            self.ports[router, agent] = "ACTIVE"
            self.states[router, agent] = ("active" if agent == active else "standby") if ha else None
        self.running[router] = set(hosts)
        self.active[router] = active
        return router

    def delete_router(self, router):
        del self.routers[router]
        for key in [key for key in self.states if key[0] == router]:
            del self.states[key], self.ports[key]

    def placement(self, router):
        """State of a router on each host according to Neutron."""
        return {self.agents[agent]["host"]: state for (r, agent), state in self.states.items() if r == router}

    @property
    def writes(self):
        return [(method, path) for method, path in self.requests if method != "GET"]

    # Behaviour of the L3 agents

    def _schedule(self, router, agent):
        if (router, agent) in self.states:
            return
        self.states[router, agent], self.ports[router, agent] = "standby", "DOWN"
        if self.agents[agent]["alive"] and (router, agent) not in self.broken:
            self._after(PORT_ACTIVE_DELAY, lambda: self._activate_port(router, agent))

    def _activate_port(self, router, agent):
        if (router, agent) in self.ports:
            self.ports[router, agent] = "ACTIVE"
            self._after(KEEPALIVED_START_DELAY, lambda: self._start(router, agent))

    def _start(self, router, agent):
        if (router, agent) in self.states:
            self.running[router].add(agent)
            if not self.active[router]:
                self._after(COLD_ELECTION_DELAY, lambda: self._elect(router))

    def _unschedule(self, router, agent):
        self.states.pop((router, agent), None)
        self.ports.pop((router, agent), None)
        if self.agents[agent]["alive"]:
            self._after(STOP_DELAY, lambda: self._stop(router, agent))

    def _stop(self, router, agent):
        self.running[router].discard(agent)
        if self.active[router] == agent:
            self.active[router] = None
            self.down_since[router] = self.now
            self._after(FAILOVER_DELAY, lambda: self._elect(router))

    def _elect(self, router):
        if self.active[router] or not self.running[router]:
            return
        agent = max(self.running[router], key=lambda agent: self.agents[agent]["host"])
        self.active[router] = agent
        self.outage[router] += self.now - self.down_since.pop(router)
        self._after(STATE_REPORT_DELAY, lambda: self._report_active(router, agent))

    def _report_active(self, router, agent):
        if (router, agent) in self.states:
            self.states[router, agent] = "active"

    # HTTP API

    def send(self, request, **kwargs):
        with self.lock:
            self.sleep(API_LATENCY)
            self.requests.append((request.method, request.path_url))
            answer = self.on_request(request.method, request.path_url) or self._answer(request)
        if isinstance(answer, Exception):
            raise answer
        response = requests.Response()
        response.request, response.url = request, request.url
        response.status_code, body = answer
        response._content = (body if isinstance(body, str) else json.dumps(body)).encode()
        response.headers["Content-Type"] = "text/html" if isinstance(body, str) else "application/json"
        return response

    def close(self):
        """Nothing to close."""

    def _answer(self, request):
        path, query = re.match(r"(?:/v2\.0)?([^?]*)\??(.*)", request.path_url).groups()
        filters = dict(item.split("=") for item in requests.utils.unquote(query.replace("+", " ")).split("&") if item)
        match request.method, *path.strip("/").split("/"):
            case "GET", "":
                return 200, {"versions": [{"id": "v2.0", "status": "CURRENT",
                                           "links": [{"rel": "self", "href": "http://neutron/v2.0/"}]}]}
            case "GET", "agents":
                return 200, {"agents": [agent for agent in self.agents.values()
                                        if agent["agent_type"] == filters["agent_type"]]}
            case "GET", "routers":
                if filters:
                    return 400, {"NeutronError": {"message": f"{list(filters)} is invalid attribute for filtering"}}
                return 200, {"routers": list(self.routers.values())}
            case "GET", "ports":
                assert filters["device_owner"] == "network:router_ha_interface"
                return 200, {"ports": [
                    {"id": str(uuid4()), "status": status, "binding:host_id": self.agents[agent]["host"]}
                    for (router, agent), status in self.ports.items() if router == filters["device_id"]]}
            case _, "routers", router, *_ if router not in self.routers:
                return 404, {"NeutronError": {"message": f"Router {router} could not be found"}}
            case "GET", "routers", router:
                return 200, {"router": self.routers[router]}
            case "GET", "routers", router, "l3-agents":
                return 200, {"agents": [{**self.agents[agent], "ha_state": state}
                                        for (r, agent), state in self.states.items() if r == router]}
            case "POST", "agents", agent, "l3-routers":
                self._schedule(json.loads(request.body)["router_id"], agent)
                return 201, {}
            case "DELETE", "agents", agent, "l3-routers", router:
                self._unschedule(router, agent)
                return 204, ""
        raise AssertionError(f"Unexpected request {request.method} {request.path_url}")


class FakeNeutronTestCase(TestCase):
    """Test case with a fake cloud made of 2 network nodes in each of its 2 availability zones."""

    def setUp(self):
        self.neutron = FakeNeutron()
        self.az1_n1, self.az1_n2, self.az2_n1, self.az2_n2 = (
            self.neutron.add_agent(host) for host in ("az1-n1", "az1-n2", "az2-n1", "az2-n2"))

        http_session = requests.Session()
        http_session.mount("http://", self.neutron)
        self.conn = Connection(
            session=session.Session(auth=token_endpoint.Token("http://neutron/", "token"), session=http_session),
            network_api_version="2")
        self.addCleanup(self.conn.close)

        for patcher in (mock.patch("time.time", self.neutron.time), mock.patch("time.monotonic", self.neutron.time),
                        mock.patch.object(selectors.DefaultSelector, "select", self.neutron.select)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def assert_moved(self, router, placement, outage=FAILOVER_DELAY):
        """Check where a router is now and that its traffic was only cut during the VRRP failover."""
        self.assertEqual(self.neutron.placement(router), placement)
        self.assertEqual(self.neutron.agents[self.neutron.active[router]]["host"],
                         next(host for host, state in placement.items() if state == "active"))
        self.assertNotIn(router, self.neutron.down_since)
        self.assertAlmostEqual(self.neutron.outage[router], outage, places=3)
