class RouterException(Exception):
    """The base exception class for all exceptions this library raises."""

    def __init__(self, message=None, extra_data=None):
        self.message = self.__class__.__name__ if message is None else message
        self.extra_data = extra_data
        super().__init__(self.message)


class L3AgentUnknownState(RouterException):
    """A mismatch occurred between L3 agent status and expected values."""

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
    """A router has no alive active Openstack L3 agent."""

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
