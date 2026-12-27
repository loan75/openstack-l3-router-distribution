from unittest import TestCase

from router_distribution import exceptions


class TestException(TestCase):
    def setUp(self):
        self.message = "mayday"

    def _do_raise_invalid_agent(self, message):
        raise exceptions.InvalidAgentError(message)

    def _do_raise_no_target(self, message):
        raise exceptions.NoTargetEvacuationFound(message)

    def _do_raise_no_active_agent(self, message):
        raise exceptions.NoActiveAgentFound(message)

    def _do_raise_router_migration_error(self, message):
        raise exceptions.RouterMigrationError(message)

    def _do_raise_agent_inventory_error(self, message):
        raise exceptions.AgentInventoryError(message)

    def _do_raise_no_active_agent_available(self, message):
        raise exceptions.NoActiveAgentAvailable(message)

    def test_invalid_agent_error(self):
        with self.assertRaises(exceptions.InvalidAgentError) as exc:
            self._do_raise_invalid_agent(self.message)
        self.assertEqual(exc.exception.args[0], self.message)

    def test_no_target_evacuation_found(self):
        with self.assertRaises(exceptions.NoTargetEvacuationFound) as exc:
            self._do_raise_no_target(self.message)
        self.assertEqual(exc.exception.args[0], self.message)

    def test_no_active_agent_found(self):
        with self.assertRaises(exceptions.NoActiveAgentFound) as exc:
            self._do_raise_no_active_agent(self.message)
        self.assertEqual(exc.exception.args[0], self.message)

    def test_router_migration_error(self):
        with self.assertRaises(exceptions.RouterMigrationError) as exc:
            self._do_raise_router_migration_error(self.message)
        self.assertEqual(exc.exception.args[0], self.message)

    def test_agent_inventory_error(self):
        with self.assertRaises(exceptions.AgentInventoryError) as exc:
            self._do_raise_agent_inventory_error(self.message)
        self.assertEqual(exc.exception.args[0], self.message)

    def test_no_active_agent_available(self):
        with self.assertRaises(exceptions.NoActiveAgentAvailable) as exc:
            self._do_raise_no_active_agent_available(self.message)
        self.assertEqual(exc.exception.args[0], self.message)
