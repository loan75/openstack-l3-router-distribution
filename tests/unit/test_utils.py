from argparse import ArgumentTypeError
from unittest import TestCase, mock

from router_distribution import utils


class TestUtils(TestCase):

    @mock.patch('router_distribution.utils.ROUTER_WEIGHT', {'router1': 100})
    @mock.patch('router_distribution.utils.get_mean_usage')
    def test_existing_router_usage(self, mean_mock):
        router_name = "router1"
        mean_mock.return_value = 100
        self.assertEqual(utils.get_router_usage(router_name), 100)

    @mock.patch('router_distribution.utils.ROUTER_WEIGHT', {'router1': 100})
    @mock.patch('router_distribution.utils.get_mean_usage')
    def test_nonexistent_router_usage(self, mean_mock):
        router_name = "router999"
        mean_mock.return_value = 20
        self.assertEqual(utils.get_router_usage(router_name), 20)

    def test_uuid_regex_ok(self):
        uuid = "825e21fb-7c45-46de-90c3-be132b369f27"
        self.assertEqual(utils.uuid_regex_type(uuid), uuid)

    def test_uuid_regex_ko(self):
        uuid = "toto"
        with self.assertRaises(ArgumentTypeError):
            utils.uuid_regex_type(uuid)

    @mock.patch('router_distribution.utils.ROUTER_WEIGHT', {'router1': 100, 'router2': 50})
    def test_mean_usage(self):
        self.assertEqual(utils.get_mean_usage(), 75)

    @mock.patch('router_distribution.utils.ROUTER_WEIGHT', {})
    def test_mean_usage_empty_router(self):
        self.assertEqual(utils.get_mean_usage(), 0)
