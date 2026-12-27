from keystoneauth1.exceptions import ClientException
from openstack.exceptions import SDKException

#: Every error an Openstack API call can raise. openstacksdk doesn't wrap the errors of keystoneauth1,
#: the library it's built on: a connection failure is a ClientException, not an SDKException.
OPENSTACK_ERRORS = (SDKException, ClientException)


class RouterException(Exception):
    """The base exception class for all exceptions this library raises."""

    def __init__(self, message=None, extra_data=None):
        self.message = self.__class__.__name__ if message is None else message
        self.extra_data = extra_data
        super().__init__(self.message)


class InvalidAgentError(RouterException):
    """An Openstack L3 agent given as input doesn't exist or can't host routers."""

    def __init__(self, message=None):
        super().__init__(message)


class NoTargetEvacuationFound(RouterException):
    """No Openstack L3 agent is available to isolate an overloaded router on."""

    def __init__(self, message=None):
        super().__init__(message)


class NoActiveAgentAvailable(RouterException):
    """No target active Openstack L3 agent is left to host a router that still needs to be distributed."""

    def __init__(self, message=None):
        super().__init__(message)


class NoActiveAgentFound(RouterException):
    """A router doesn't have exactly one alive active Openstack L3 agent."""

    def __init__(self, message=None):
        super().__init__(message)


class RouterMigrationError(RouterException):
    """A router migration failed because of an Openstack SDK error or a state transition timeout."""

    def __init__(self, message=None):
        super().__init__(message)


class AgentInventoryError(RouterException):
    """Building the Openstack L3 agent inventory failed because of an Openstack SDK error."""

    def __init__(self, message=None):
        super().__init__(message)


class RouterNotFound(RouterException):
    """A router was deleted from Openstack since the inventory was built."""

    def __init__(self, message=None):
        super().__init__(message)


class DistributionStopped(RouterException):
    """The distribution stopped before the end (too many failures, or stop requested by the operator)."""

    def __init__(self, message=None):
        super().__init__(message)


class DistributionIncomplete(RouterException):
    """The distribution is over but some routers are not where they were expected to be."""

    def __init__(self, message=None):
        super().__init__(message)
