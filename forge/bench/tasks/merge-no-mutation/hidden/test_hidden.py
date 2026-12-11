import copy
import unittest

from config import merge


class HiddenMergeTest(unittest.TestCase):
    def setUp(self):
        self.base = {"db": {"host": "localhost", "opts": {"ssl": False}}, "tags": ["a"]}
        self.override = {"db": {"opts": {"ssl": True}, "pool": {"size": 5}}, "tags": ["b"]}
        self.base_copy = copy.deepcopy(self.base)
        self.override_copy = copy.deepcopy(self.override)

    def test_inputs_untouched(self):
        merge(self.base, self.override)
        self.assertEqual(self.base, self.base_copy)
        self.assertEqual(self.override, self.override_copy)

    def test_result_is_independent(self):
        result = merge(self.base, self.override)
        result["db"]["pool"]["size"] = 99
        result["db"]["host"] = "changed"
        result["tags"].append("z")
        self.assertEqual(self.override, self.override_copy)
        self.assertEqual(self.base, self.base_copy)

    def test_values(self):
        self.assertEqual(merge(self.base, self.override),
                         {"db": {"host": "localhost", "opts": {"ssl": True}, "pool": {"size": 5}},
                          "tags": ["b"]})

    def test_dict_replaces_scalar(self):
        self.assertEqual(merge({"a": 1}, {"a": {"b": 2}}), {"a": {"b": 2}})
