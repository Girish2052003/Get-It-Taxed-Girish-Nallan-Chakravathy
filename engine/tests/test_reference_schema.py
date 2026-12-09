"""Citation alternatives must remain exclusive in subset grammar decoders."""
import itertools
import unittest

from getittaxed.planning_schemas import REFERENCE, TEXT
from getittaxed.providers import ProviderError, _portable_schema, _validate_shape


class ReferenceSchemaTests(unittest.TestCase):
    def test_each_wire_alternative_rejects_the_other_location_field(self):
        wire = _portable_schema(REFERENCE)
        both = {"sheet": "Future worksheet", "cell": "F23", "instruction_id": "current-note"}
        branches = wire["oneOf"]
        self.assertEqual(len(branches), 2)
        for branch in branches:
            with self.subTest(branch=branch):
                with self.assertRaises(ProviderError):
                    _validate_shape(both, branch)
                with self.assertRaises(ProviderError):
                    _validate_shape({"sheet": "Future worksheet"}, branch)
        for locator in ("cell", "instruction_id"):
            reference = {"sheet": "Future worksheet", locator: "F23" if locator == "cell" else "current-note"}
            matches = 0
            for branch in branches:
                try:
                    _validate_shape(reference, branch)
                    matches += 1
                except ProviderError:
                    pass
            self.assertEqual(matches, 1)

    def test_explicit_branches_preserve_all_existing_reference_constraints(self):
        previous = {"type": "object", "properties": {
            "sheet": TEXT, "cell": TEXT, "instruction_id": TEXT, "text": TEXT},
            "required": ["sheet"], "additionalProperties": False,
            "oneOf": [{"required": ["cell"]}, {"required": ["instruction_id"]}]}
        keys = ("sheet", "cell", "instruction_id", "text", "unexpected")
        for count in range(len(keys) + 1):
            for selected in itertools.combinations(keys, count):
                for malformed in (None, *selected):
                    value = {key: (7 if key == malformed else "current-template-reference") for key in selected}
                    valid = ("sheet" in selected and ("cell" in selected) != ("instruction_id" in selected)
                             and "unexpected" not in selected and malformed is None)
                    for contract in (previous, REFERENCE, _portable_schema(REFERENCE)):
                        with self.subTest(value=value):
                            if valid:
                                _validate_shape(value, contract)
                            else:
                                with self.assertRaises(ProviderError):
                                    _validate_shape(value, contract)


if __name__ == "__main__":
    unittest.main()
