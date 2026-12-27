import json
import tempfile
from argparse import ArgumentTypeError
from pathlib import Path
from unittest import TestCase, mock

from router_distribution import utils


class TestUtils(TestCase):

    @mock.patch('router_distribution.utils.get_mean_usage')
    def test_existing_router_usage(self, mean_mock):
        router_weights = {'router1': 100}
        mean_mock.return_value = 100
        self.assertEqual(
            utils.get_router_usage('router1', router_weights), 100)

    @mock.patch('router_distribution.utils.get_mean_usage')
    def test_nonexistent_router_usage(self, mean_mock):
        router_weights = {'router1': 100}
        mean_mock.return_value = 20
        self.assertEqual(
            utils.get_router_usage('router999', router_weights), 20)

    def test_uuid_ok(self):
        uuid = "825e21fb-7c45-46de-90c3-be132b369f27"
        self.assertEqual(utils.uuid_type(uuid), uuid)
        self.assertEqual(utils.uuid_type(uuid.upper()), uuid)

    def test_uuid_ko(self):
        for uuid in ("toto", "-" * 36, "b48f230d-8e41-4fae-a975-f1b502fe588"):
            with self.subTest(uuid), self.assertRaises(ArgumentTypeError):
                utils.uuid_type(uuid)

    def test_non_negative_int(self):
        self.assertEqual(utils.non_negative_int_type("0"), 0)
        self.assertEqual(utils.non_negative_int_type("15"), 15)
        for value in ("-1", "1.5", "toto", ""):
            with self.subTest(value), self.assertRaises(ArgumentTypeError):
                utils.non_negative_int_type(value)

    def test_positive_int(self):
        self.assertEqual(utils.positive_int_type("1"), 1)
        for value in ("0", "-1", "toto"):
            with self.subTest(value), self.assertRaises(ArgumentTypeError):
                utils.positive_int_type(value)

    def test_mean_usage(self):
        self.assertEqual(utils.get_mean_usage(
            {'router1': 100, 'router2': 50}), 75)

    def test_mean_usage_empty_router(self):
        self.assertEqual(utils.get_mean_usage({}), utils.DEFAULT_ROUTER_USAGE)

    def test_load_router_weights(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "weights.json"
            path.write_text(json.dumps({"ROUTER1": 10, "router2": 5.5}))
            self.assertEqual(
                utils.load_router_weights(str(path)),
                {"router1": 10.0, "router2": 5.5})

    def test_load_router_weights_missing_file(self):
        with self.assertRaises(ArgumentTypeError):
            utils.load_router_weights("/does/not/exist.json")

    def test_load_router_weights_invalid_json(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "weights.json"
            path.write_text("not json")
            with self.assertRaises(ArgumentTypeError):
                utils.load_router_weights(str(path))

    def test_load_router_weights_not_an_object(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "weights.json"
            path.write_text(json.dumps([1, 2, 3]))
            with self.assertRaises(ArgumentTypeError):
                utils.load_router_weights(str(path))

    def test_load_router_weights_non_numeric_value(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "weights.json"
            for weight in ("not-a-number", -1, float("nan"), float("inf")):
                path.write_text(json.dumps({"router1": weight}))
                with self.subTest(weight), self.assertRaises(ArgumentTypeError):
                    utils.load_router_weights(str(path))
