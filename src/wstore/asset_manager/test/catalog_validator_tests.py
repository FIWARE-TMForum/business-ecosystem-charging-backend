# -*- coding: utf-8 -*-

from django.test import TestCase
from parameterized import parameterized

from wstore.asset_manager.catalog_validator import CatalogValidator
from wstore.asset_manager.errors import ProductError


class CatalogValidatorTestCase(TestCase):
    tags = ("catalog-validator",)

    @parameterized.expand([
        ("no_chars_field", {}),
        ("empty_chars", {"productSpecCharacteristic": []}),
        ("char_without_name", {"productSpecCharacteristic": [{"productSpecCharacteristicValue": [{"value": "a"}]}]}),
        ("license_without_values_field", {"productSpecCharacteristic": [{"name": "License"}]}),
        ("license_null_values", {"productSpecCharacteristic": [{"name": "License", "productSpecCharacteristicValue": None}]}),
        ("license_empty_values", {"productSpecCharacteristic": [{"name": "License", "productSpecCharacteristicValue": []}]}),
    ])
    def test_parse_characteristics_tolerates_missing_fields(self, name, spec):
        validator = CatalogValidator()

        self.assertEqual((None, None, None, None), validator.parse_characteristics(spec))
        self.assertFalse(validator._has_terms)

    def test_parse_characteristics_license_value(self):
        validator = CatalogValidator()
        validator.parse_characteristics(
            {"productSpecCharacteristic": [{"name": "License", "productSpecCharacteristicValue": [{"value": "MIT"}]}]}
        )

        self.assertTrue(validator._has_terms)

    def test_parse_characteristics_digital_without_values_is_rejected(self):
        validator = CatalogValidator()
        spec = {"productSpecCharacteristic": [{"name": "Asset Type", "productSpecCharacteristicValue": []}]}

        with self.assertRaises(ProductError):
            validator.parse_characteristics(spec)

    def test_parse_characteristics_multiple_values_are_rejected(self):
        validator = CatalogValidator()
        spec = {"productSpecCharacteristic": [
            {"name": "License", "productSpecCharacteristicValue": [{"value": "a"}, {"value": "b"}]}
        ]}

        with self.assertRaises(ProductError):
            validator.parse_characteristics(spec)
