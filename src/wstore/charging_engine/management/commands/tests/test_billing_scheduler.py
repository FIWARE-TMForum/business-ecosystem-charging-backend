# -*- coding: utf-8 -*-

# Copyright (c) 2025 Future Internet Consulting and Development Solutions S.L.

# This file belongs to the business-charging-backend
# of the Business API Ecosystem.

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

import datetime
from contextlib import ExitStack
from copy import deepcopy
from decimal import Decimal
from unittest.mock import ANY, MagicMock, patch, call

from django.test import TestCase

from wstore.management.commands.billing_scheduler import Command


BUNDLE_POP_ID = "urn:ngsi-ld:product-offering-price:bundle-1"
RECURRING_POP_ID = "urn:ngsi-ld:product-offering-price:recurring-1"
USAGE_POP_ID = "urn:ngsi-ld:product-offering-price:usage-1"
ONETIME_POP_ID = "urn:ngsi-ld:product-offering-price:onetime-1"
PRODUCT_ID = "urn:ngsi-ld:product:product-1"
PRODUCT_START_DATE = "2026-03-01T00:00:00Z"

BUNDLE_POP = {
    "id": BUNDLE_POP_ID,
    "isBundle": True,
    "bundledPopRelationship": [{"id": RECURRING_POP_ID, "href": RECURRING_POP_ID, "name": "Monthly charge"}],
}

RECURRING_POP = {
    "id": RECURRING_POP_ID,
    "isBundle": False,
    "priceType": "recurring",
    "recurringChargePeriodLength": 1,
    "recurringChargePeriodType": "month",
    "price": {"unit": "EUR", "value": 10.0},
    "name": "Monthly charge",
    "description": "Monthly recurring charge",
}

USAGE_POP = {
    "id": USAGE_POP_ID,
    "isBundle": False,
    "priceType": "usage",
    "price": {"unit": "EUR", "value": 0.5},
    "name": "Usage charge",
    "description": "Pay per use",
    "unitOfMeasure": {"amount": 1.0, "units": "mins"},
}

ONETIME_POP = {
    "id": ONETIME_POP_ID,
    "isBundle": False,
    "priceType": "one time",
    "price": {"unit": "EUR", "value": 5.0},
    "name": "One time charge",
}

PRODUCT = {
    "id": PRODUCT_ID,
    "productOffering": {"id": "offering-1"},
    "status": "active",
    "startDate": PRODUCT_START_DATE,
    "productPrice": [
        {"productOfferingPrice": {"id": BUNDLE_POP_ID, "href": BUNDLE_POP_ID}},
        {"productOfferingPrice": {"id": RECURRING_POP_ID, "href": RECURRING_POP_ID}},
    ],
    "billingAccount": {"id": "billing-acc-1", "href": "billing-acc-1"},
    "relatedParty": [{"id": "party-1", "role": "customer", "@referredType": "Organization"}],
}

ACBR_EXPIRED = {
    "id": "acbr-1",
    "date": "2026-04-01T00:00:00Z",
    "isBilled": True,
    "periodCoverage": {
        "startDateTime": "2026-04-01T00:00:00Z",
        "endDateTime": "2026-04-30T23:59:59Z",
    },
}

ACBR_NOT_EXPIRED = {
    "id": "acbr-2",
    "date": "2026-05-01T00:00:00Z",
    "isBilled": True,
    "periodCoverage": {
        "startDateTime": "2026-05-01T00:00:00Z",
        "endDateTime": "2026-05-31T23:59:59Z",
    },
}

PRICE = {
    "priceId": RECURRING_POP_ID,
    "priceType": "recurring",
    "recurringChargePeriod": "1 month",
    "name": "Monthly charge",
    "description": "Monthly recurring charge",
    "price": {
        "taxRate": "21",
        "dutyFreeAmount": {"unit": "EUR", "value": "10.00"},
        "taxIncludedAmount": {"unit": "EUR", "value": "12.10"},
    },
}

TODAY = datetime.datetime(2026, 5, 31, tzinfo=datetime.timezone.utc)


def offering(mode):
    return {"productOfferingTerm": [{"name": "Procurement", "description": mode}]}


class BillingSchedulerGetPopComponentsTestCase(TestCase):

    def setUp(self):
        self.command = Command.__new__(Command)
        self.command._inventory_client = MagicMock()
        self.command._billing_client = MagicMock()
        self.command._price_engine = MagicMock()
        self.command._usage_client = MagicMock()
        self.command._local_engine = MagicMock()

    def test_returns_only_non_bundle_components(self):
        self.command._inventory_client.get_price_component.side_effect = [BUNDLE_POP, RECURRING_POP]

        result = self.command._get_pop_components(PRODUCT["productPrice"])

        self.assertEqual(result, [RECURRING_POP])

    def test_returns_multiple_components(self):
        product_prices = [
            {"productOfferingPrice": {"id": BUNDLE_POP_ID}},
            {"productOfferingPrice": {"id": RECURRING_POP_ID}},
            {"productOfferingPrice": {"id": USAGE_POP_ID}},
        ]
        self.command._inventory_client.get_price_component.side_effect = [BUNDLE_POP, RECURRING_POP, USAGE_POP]

        result = self.command._get_pop_components(product_prices)

        self.assertEqual(result, [RECURRING_POP, USAGE_POP])

    def test_returns_empty_when_all_bundles(self):
        self.command._inventory_client.get_price_component.return_value = BUNDLE_POP

        result = self.command._get_pop_components(PRODUCT["productPrice"])

        self.assertEqual(result, [])


class BillingSchedulerGetPopsToBillTestCase(TestCase):

    def setUp(self):
        self.command = Command.__new__(Command)
        self.command._inventory_client = MagicMock()
        self.command._billing_client = MagicMock()
        self.command._price_engine = MagicMock()
        self.command._usage_client = MagicMock()
        self.command._local_engine = MagicMock()
        self.command._local_engine._build_period_coverage.return_value = {
            "startDateTime": "2026-05-01T00:00:01Z",
            "endDateTime": "2026-05-31T23:59:59Z",
        }

    def test_skips_onetime_pops(self):
        self.command._billing_client.get_acbrs.return_value = [ACBR_EXPIRED]

        pops_to_bill, usage_period, pops_to_process = self.command._get_pops_to_bill(
            PRODUCT_ID, [ONETIME_POP], TODAY, PRODUCT_START_DATE
        )

        self.assertEqual(pops_to_bill, {})
        self.assertIsNone(usage_period)
        self.assertEqual(pops_to_process, [])
        self.command._billing_client.get_acbrs.assert_not_called()

    def test_skips_pop_with_no_acbrs_and_first_period_not_expired(self):
        self.command._billing_client.get_acbrs.return_value = []

        pops_to_bill, usage_period, pops_to_process = self.command._get_pops_to_bill(
            PRODUCT_ID, [RECURRING_POP], TODAY, PRODUCT_START_DATE
        )

        self.assertEqual(pops_to_bill, {})
        self.assertIsNone(usage_period)
        self.assertEqual(pops_to_process, [])

    def test_skips_pop_with_no_end_date(self):
        acbr_no_end = {**ACBR_EXPIRED, "periodCoverage": {"startDateTime": "2026-04-01T00:00:00Z"}}
        self.command._billing_client.get_acbrs.return_value = [acbr_no_end]

        pops_to_bill, usage_period, pops_to_process = self.command._get_pops_to_bill(
            PRODUCT_ID, [RECURRING_POP], TODAY, PRODUCT_START_DATE
        )

        self.assertEqual(pops_to_bill, {})

    def test_skips_pop_not_expired(self):
        self.command._billing_client.get_acbrs.return_value = [ACBR_NOT_EXPIRED]

        pops_to_bill, usage_period, pops_to_process = self.command._get_pops_to_bill(
            PRODUCT_ID, [RECURRING_POP], TODAY, PRODUCT_START_DATE
        )

        self.assertEqual(pops_to_bill, {})
        self.assertIsNone(usage_period)
        self.assertEqual(pops_to_process, [])

    def test_includes_expired_recurring_pop(self):
        next_period = {"startDateTime": "2026-05-01T00:00:01Z", "endDateTime": "2026-05-30T23:59:59Z"}
        self.command._local_engine._build_period_coverage.return_value = next_period
        self.command._billing_client.get_acbrs.return_value = [ACBR_EXPIRED]

        pops_to_bill, usage_period, pops_to_process = self.command._get_pops_to_bill(
            PRODUCT_ID, [RECURRING_POP], TODAY, PRODUCT_START_DATE
        )

        self.assertIn(RECURRING_POP_ID, pops_to_bill)
        self.assertEqual(pops_to_bill[RECURRING_POP_ID]["periodCoverage"], next_period)
        self.assertEqual(pops_to_bill[RECURRING_POP_ID]["type"], "recurring")
        self.assertIsNone(usage_period)
        self.assertEqual(pops_to_process, [RECURRING_POP])
        self.command._local_engine._build_period_coverage.assert_called_once_with("1 month", ANY)

    def test_sets_usage_period_for_usage_pop(self):
        next_period = {"startDateTime": "2026-05-01T00:00:01Z", "endDateTime": "2026-05-30T23:59:59Z"}
        self.command._local_engine._build_period_coverage.return_value = next_period
        self.command._billing_client.get_acbrs.return_value = [ACBR_EXPIRED]

        pops_to_bill, usage_period, pops_to_process = self.command._get_pops_to_bill(
            PRODUCT_ID, [USAGE_POP], TODAY, PRODUCT_START_DATE
        )

        self.assertIn(USAGE_POP_ID, pops_to_bill)
        self.assertEqual(usage_period, next_period)
        self.assertEqual(pops_to_process, [USAGE_POP])

    def test_multiple_pops_some_expired(self):
        self.command._local_engine._build_period_coverage.return_value = {
            "startDateTime": "2026-05-01T00:00:01Z",
            "endDateTime": "2026-05-30T23:59:59Z",
        }
        self.command._billing_client.get_acbrs.side_effect = [
            [ACBR_EXPIRED],
            [ACBR_NOT_EXPIRED],
        ]

        pops_to_bill, _, pops_to_process = self.command._get_pops_to_bill(
            PRODUCT_ID, [RECURRING_POP, USAGE_POP], TODAY, PRODUCT_START_DATE
        )

        self.assertIn(RECURRING_POP_ID, pops_to_bill)
        self.assertNotIn(USAGE_POP_ID, pops_to_bill)
        self.assertEqual(pops_to_process, [RECURRING_POP])


class BillingSchedulerProcessProductTestCase(TestCase):

    def setUp(self):
        refresh_patch = patch("wstore.management.commands.billing_scheduler.on_usage_refreshed")
        self.refresh_accounting = refresh_patch.start()
        self.addCleanup(refresh_patch.stop)

        self.command = Command()
        self.command._catalog = MagicMock()
        self.command._catalog.get_offering.return_value = offering("automatic")
        self.command._inventory_client = MagicMock()
        self.command._billing_client = MagicMock()
        self.command._price_engine = MagicMock()
        self.command._usage_client = MagicMock()
        self.command._local_engine = MagicMock()

        self.next_period = {"startDateTime": "2026-05-01T00:00:01Z", "endDateTime": "2026-05-30T23:59:59Z"}
        self.command._local_engine._build_period_coverage.return_value = self.next_period
        self.command._inventory_client.get_price_component.side_effect = [BUNDLE_POP, RECURRING_POP]
        self.command._billing_client.get_acbrs.return_value = [ACBR_EXPIRED]
        self.command._price_engine.calculate_prices.return_value = [PRICE]
        self.command._billing_client.create_customer_rate.return_value = {"id": "new-acbr-1"}

    def test_skips_product_with_no_product_price(self):
        product = {**PRODUCT, "productPrice": []}

        self.command._process_product(product, TODAY, refresh_accounting=True)

        self.command._catalog.get_offering.assert_not_called()
        self.command._billing_client.create_customer_bill.assert_not_called()

    def test_missing_procurement_defaults_to_manual(self):
        self.command._catalog.get_offering.return_value = {}

        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        self.command._inventory_client.get_price_component.assert_not_called()
        self.command._billing_client.create_customer_bill.assert_not_called()

    def test_skips_product_when_no_pops_to_bill(self):
        self.command._billing_client.get_acbrs.return_value = [ACBR_NOT_EXPIRED]

        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        self.command._billing_client.create_customer_bill.assert_not_called()

    def test_creates_acbr_and_customer_bill(self):
        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        self.command._billing_client.create_customer_rate.assert_called_once()
        self.command._billing_client.create_customer_bill.assert_called_once()
        _, kwargs = self.command._billing_client.create_customer_bill.call_args
        self.assertEqual(kwargs.get("cb_state") or self.command._billing_client.create_customer_bill.call_args[0][2], "new")

    def test_customer_bill_created_with_state_new(self):
        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        args, kwargs = self.command._billing_client.create_customer_bill.call_args
        cb_state = kwargs.get("cb_state", args[2] if len(args) > 2 else None)
        self.assertEqual(cb_state, "new")

    def test_renewal_bill_uses_existing_bill_date_without_extra_due_date(self):
        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)
        bill = self.command._billing_client.create_customer_bill.call_args[0][1]
        self.assertIn('billDate', bill)
        self.assertNotIn('paymentDueDate', bill)

    def test_gets_usages_for_usage_pop(self):
        self.command._inventory_client.get_price_component.side_effect = [BUNDLE_POP, USAGE_POP]
        usage_price = {**PRICE, "priceId": USAGE_POP_ID, "priceType": "usage"}
        self.command._price_engine.calculate_prices.return_value = [usage_price]
        self.command._usage_client.get_customer_usage_in_period.return_value = [{"id": "usage-1"}]

        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        self.command._usage_client.get_customer_usage_in_period.assert_called_once_with(
            PRODUCT_ID,
            self.next_period["startDateTime"],
            self.next_period["endDateTime"],
        )

    def test_skips_prices_not_in_pops_to_bill(self):
        other_price = {**PRICE, "priceId": "other-pop-id"}
        self.command._price_engine.calculate_prices.return_value = [other_price]

        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        self.command._billing_client.create_customer_rate.assert_not_called()
        self.command._billing_client.create_customer_bill.assert_not_called()

    def test_passes_pop_components_to_calculate_prices(self):
        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        _, kwargs = self.command._price_engine.calculate_prices.call_args
        self.assertIn("pop_components", kwargs)
        self.assertEqual(kwargs["pop_components"], [RECURRING_POP])


USAGE_POP_WITH_SPEC = {
    "id": USAGE_POP_ID,
    "isBundle": False,
    "priceType": "usage",
    "price": {"unit": "EUR", "value": 0.5},
    "name": "Usage charge",
    "description": "Pay per use",
    "unitOfMeasure": {"amount": 1.0, "units": "mins"},
    "usageSpecId": "urn:ngsi-ld:usageSpecification:spec-1",
}

REAL_USAGES = [
    {
        "id": "usage-1",
        "usageSpecification": {"id": "urn:ngsi-ld:usageSpecification:spec-1"},
        "usageCharacteristic": [{"name": "mins", "value": 20}],
    }
]

UNMATCHED_USAGES = [
    {
        "usageSpecification": {"id": "urn:ngsi-ld:usageSpecification:OTHER"},
        "usageCharacteristic": [{"name": "mins", "value": 20}],
    }
]


class BillingSchedulerFullFlowTestCase(TestCase):
    """Integration-style tests that run the full logic without mocking internal methods.
    Only external dependencies (HTTP clients) are mocked."""

    def setUp(self):
        refresh_patch = patch("wstore.management.commands.billing_scheduler.on_usage_refreshed")
        self.refresh_accounting = refresh_patch.start()
        self.addCleanup(refresh_patch.stop)

        self.command = Command()
        self.command._catalog = MagicMock()
        self.command._catalog.get_offering.return_value = offering("automatic")
        self.command._inventory_client = MagicMock()
        self.command._billing_client = MagicMock()
        self.command._price_engine = MagicMock()
        self.command._usage_client = MagicMock()

        from wstore.charging_engine.engines.local_engine import LocalEngine
        self.command._local_engine = LocalEngine(None)

    def _setup_product(self, pop_components, acbrs_by_pop_id, prices, created_acbr_id="new-acbr-1"):
        self.command._inventory_client.get_price_component.side_effect = [BUNDLE_POP] + pop_components
        self.command._billing_client.get_acbrs.side_effect = [
            acbrs_by_pop_id.get(pop["id"], []) for pop in pop_components
        ]
        self.command._price_engine.calculate_prices.return_value = prices
        self.command._billing_client.create_customer_rate.return_value = {"id": created_acbr_id}
        self.command._billing_client.create_customer_bill.return_value = {"id": "new-cb-1"}

    def test_full_flow_creates_acbr_for_expired_recurring_pop(self):
        self._setup_product(
            pop_components=[RECURRING_POP],
            acbrs_by_pop_id={RECURRING_POP_ID: [ACBR_EXPIRED]},
            prices=[PRICE]
        )

        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        self.command._billing_client.create_customer_rate.assert_called_once()
        call_kwargs = self.command._billing_client.create_customer_rate.call_args[1]
        self.assertEqual(call_kwargs["rate_type"], "recurring")
        self.assertEqual(call_kwargs["product_id"], PRODUCT_ID)
        self.assertEqual(call_kwargs["priceId"], RECURRING_POP_ID)

        self.command._billing_client.create_customer_bill.assert_called_once()
        cb_args = self.command._billing_client.create_customer_bill.call_args
        self.assertEqual(cb_args[0][0], [{"id": "new-acbr-1"}])
        self.assertEqual(cb_args[1].get("cb_state") or cb_args[0][2], "new")

    def test_full_flow_no_acbr_for_non_expired_pop(self):
        self._setup_product(
            pop_components=[RECURRING_POP],
            acbrs_by_pop_id={RECURRING_POP_ID: [ACBR_NOT_EXPIRED]},
            prices=[PRICE],
        )

        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        self.command._billing_client.create_customer_rate.assert_not_called()
        self.command._billing_client.create_customer_bill.assert_not_called()

    def test_full_flow_only_bills_expired_pops_when_mixed(self):
        product_with_two_pops = {
            **PRODUCT,
            "productPrice": [
                {"productOfferingPrice": {"id": BUNDLE_POP_ID, "href": BUNDLE_POP_ID}},
                {"productOfferingPrice": {"id": RECURRING_POP_ID, "href": RECURRING_POP_ID}},
                {"productOfferingPrice": {"id": USAGE_POP_ID, "href": USAGE_POP_ID}},
            ],
        }
        usage_price = {**PRICE, "priceId": USAGE_POP_ID, "priceType": "usage"}

        self.command._inventory_client.get_price_component.side_effect = [
            BUNDLE_POP, RECURRING_POP, USAGE_POP
        ]
        self.command._billing_client.get_acbrs.side_effect = [
            [ACBR_EXPIRED],      # recurring → expired → should bill
            [ACBR_NOT_EXPIRED],  # usage → not expired → should skip
        ]
        self.command._price_engine.calculate_prices.return_value = [PRICE, usage_price]
        self.command._billing_client.create_customer_rate.return_value = {"id": "new-acbr-1"}
        self.command._billing_client.create_customer_bill.return_value = {"id": "new-cb-1"}

        self.command._process_product(product_with_two_pops, TODAY, refresh_accounting=True)

        self.assertEqual(self.command._billing_client.create_customer_rate.call_count, 1)
        call_kwargs = self.command._billing_client.create_customer_rate.call_args[1]
        self.assertEqual(call_kwargs["priceId"], RECURRING_POP_ID)

    def test_full_flow_skips_onetime_pop(self):
        self.command._inventory_client.get_price_component.side_effect = [BUNDLE_POP, ONETIME_POP]
        self.command._billing_client.get_acbrs.return_value = [ACBR_EXPIRED]

        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        self.command._billing_client.get_acbrs.assert_not_called()
        self.command._billing_client.create_customer_rate.assert_not_called()

    def test_full_flow_period_coverage_built_correctly(self):
        self._setup_product(
            pop_components=[RECURRING_POP],
            acbrs_by_pop_id={RECURRING_POP_ID: [ACBR_EXPIRED]},
            prices=[PRICE],
        )

        self.command._process_product(PRODUCT, TODAY, refresh_accounting=True)

        call_kwargs = self.command._billing_client.create_customer_rate.call_args[1]
        period = call_kwargs["coverage_period"]
        self.assertIn("startDateTime", period)
        self.assertIn("endDateTime", period)
        # next period starts exactly at ACBR_EXPIRED endDateTime (no +1s adjustment)
        self.assertEqual(period["startDateTime"], "2026-04-30T23:59:59Z")



class BillingSchedulerHandleTestCase(TestCase):

    def setUp(self):
        enabled_patch = patch("wstore.management.commands.billing_scheduler.has_pull_accounting_plugins",
                              return_value=True)
        self.accounting_enabled = enabled_patch.start()
        self.addCleanup(enabled_patch.stop)

        self.command = Command()
        self.command._inventory_client = MagicMock()
        self.command._billing_client = MagicMock()
        self.command._price_engine = MagicMock()
        self.command._usage_client = MagicMock()
        self.command._local_engine = MagicMock()
        self.command._process_product = MagicMock()

    def test_paginates_until_page_smaller_than_limit(self):
        page1 = [PRODUCT] * 100
        page2 = [PRODUCT] * 50
        self.command._inventory_client.get_products.side_effect = [page1, page2]

        self.command.handle()

        self.assertEqual(self.command._inventory_client.get_products.call_count, 2)
        self.command._inventory_client.get_products.assert_any_call({"status": "active", "limit": 100, "offset": 0})
        self.command._inventory_client.get_products.assert_any_call({"status": "active", "limit": 100, "offset": 100})
        self.accounting_enabled.assert_called_once_with()

    def test_no_pull_plugins_still_processes_products_without_accounting_refresh(self):
        self.accounting_enabled.return_value = False
        other = {**PRODUCT, "id": "product-2"}
        self.command._inventory_client.get_products.return_value = [PRODUCT, other]

        self.command.handle()

        self.assertEqual(2, self.command._process_product.call_count)
        self.command._process_product.assert_any_call(PRODUCT, ANY, refresh_accounting=False)
        self.command._process_product.assert_any_call(other, ANY, refresh_accounting=False)
        self.accounting_enabled.assert_called_once_with()

    def test_new_run_rechecks_plugin_availability(self):
        self.accounting_enabled.side_effect = [False, True]
        self.command._inventory_client.get_products.return_value = [PRODUCT]

        self.command.handle()
        self.command.handle()

        self.assertEqual(2, self.accounting_enabled.call_count)
        self.assertEqual([False, True], [
            c.kwargs["refresh_accounting"] for c in self.command._process_product.call_args_list
        ])

    def test_stops_on_empty_page(self):
        self.command._inventory_client.get_products.return_value = []

        self.command.handle()

        self.command._inventory_client.get_products.assert_called_once()
        self.command._process_product.assert_not_called()

    def test_processes_each_product(self):
        products = [PRODUCT, {**PRODUCT, "id": "product-2"}]
        self.command._inventory_client.get_products.side_effect = [products, []]

        self.command.handle()

        self.assertEqual(self.command._process_product.call_count, 2)

    def test_continues_on_product_error(self):
        product2 = {**PRODUCT, "id": "product-2"}
        self.command._inventory_client.get_products.side_effect = [[PRODUCT, product2], []]
        self.command._process_product.side_effect = [Exception("something failed"), None]

        self.command.handle()

        self.assertEqual(self.command._process_product.call_count, 2)


PRODUCT_USAGE_ONLY = {
    "id": PRODUCT_ID,
    "productOffering": {"id": "offering-1"},
    "status": "active",
    "startDate": PRODUCT_START_DATE,
    "productPrice": [
        {"productOfferingPrice": {"id": USAGE_POP_ID, "href": USAGE_POP_ID}},
    ],
    "billingAccount": {"id": "billing-acc-1", "href": "billing-acc-1"},
    "relatedParty": [{"id": "party-1", "role": "customer", "@referredType": "Organization"}],
}


class BillingSchedulerSystemTestCase(TestCase):
    """Billing flow tests with HTTP clients mocked and
    PriceEngine and LocalEngine run for real so usage matching is exercised."""

    def setUp(self):
        enabled_patch = patch("wstore.management.commands.billing_scheduler.has_pull_accounting_plugins",
                              return_value=True)
        self.accounting_enabled = enabled_patch.start()
        self.addCleanup(enabled_patch.stop)

        refresh_patch = patch("wstore.management.commands.billing_scheduler.on_usage_refreshed")
        self.refresh_accounting = refresh_patch.start()
        self.addCleanup(refresh_patch.stop)

        from wstore.charging_engine.pricing_engine import PriceEngine
        from wstore.charging_engine.engines.local_engine import LocalEngine

        self.command = Command()
        self.command._catalog = MagicMock()
        self.command._catalog.get_offering.return_value = offering("automatic")
        self.command._inventory_client = MagicMock()
        self.command._billing_client = MagicMock()
        self.command._usage_client = MagicMock()
        self.command._local_engine = LocalEngine(None)

        self.price_engine = PriceEngine()
        self.price_engine._calculate_taxes = MagicMock(return_value=0)
        self.command._price_engine = self.price_engine

        self.command._inventory_client.get_products.side_effect = [[PRODUCT_USAGE_ONLY], []]
        self.command._inventory_client.get_price_component.return_value = USAGE_POP_WITH_SPEC
        self.command._billing_client.get_acbrs.return_value = [ACBR_EXPIRED]
        self.command._billing_client.create_customer_rate.return_value = {"id": "new-acbr-1"}
        self.command._billing_client.create_customer_bill.return_value = {"id": "new-cb-1"}

    def _get_acbr_kwargs(self):
        return self.command._billing_client.create_customer_rate.call_args[1]

    def test_manual_products_skip_recurring_and_usage_billing(self):
        self.command._catalog.get_offering.return_value = offering("Manual")
        self.command._inventory_client.get_products.side_effect = [[PRODUCT, {**PRODUCT_USAGE_ONLY, "id": "usage"}]]

        self.command.handle(date="2026-05-31")

        self.command._catalog.get_offering.assert_called_once_with("offering-1")
        self.command._inventory_client.get_price_component.assert_not_called()
        self.refresh_accounting.assert_not_called()
        self.command._usage_client.update_usage_state.assert_not_called()
        self.command._billing_client.create_customer_rate.assert_not_called()
        self.command._billing_client.create_customer_bill.assert_not_called()

    def test_mixed_order_only_bills_automatic_and_semi_products(self):
        products = [
            {**PRODUCT, "id": mode, "name": "oid-1", "productOffering": {"id": mode}}
            for mode in ("manual", "automatic", "payment-automatic")
        ]
        self.command._inventory_client.get_products.side_effect = [products]
        self.command._catalog.get_offering.side_effect = offering
        self.command._inventory_client.get_price_component.side_effect = {
            BUNDLE_POP_ID: BUNDLE_POP, RECURRING_POP_ID: RECURRING_POP,
        }.__getitem__
        self.command._billing_client.get_acbrs.return_value = []

        self.command.handle(date="2026-05-31")

        rates = self.command._billing_client.create_customer_rate.call_args_list
        self.assertEqual([rate.kwargs["product_id"] for rate in rates], ["automatic", "payment-automatic"])
        self.assertEqual(self.command._billing_client.create_customer_bill.call_count, 2)

    def test_acbr_price_correct_when_usage_matches(self):
        # 20 mins * 0.5 EUR/min = 10.0 EUR, tax 0%
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES

        self.command.handle()

        self.command._billing_client.create_customer_rate.assert_called_once()
        kwargs = self._get_acbr_kwargs()
        self.assertEqual(kwargs["priceId"], USAGE_POP_ID)
        self.assertEqual(kwargs["tax_excluded"], "10.0")
        self.assertEqual(kwargs["tax_included"], "10.00")
        self.assertEqual(kwargs["tax_rate"], "0")
        self.assertEqual(kwargs["tax"], "0.00")

    def test_acbr_price_correct_with_tax(self):
        # 20 mins * 0.5 EUR/min = 10.0 EUR, tax 21% → 12.10 EUR
        self.price_engine._calculate_taxes.return_value = 21
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES

        self.command.handle()

        kwargs = self._get_acbr_kwargs()
        self.assertEqual(kwargs["tax_excluded"], "10.0")
        self.assertEqual(kwargs["tax_included"], "12.10")
        self.assertEqual(kwargs["tax_rate"], "21")
        self.assertEqual(kwargs["tax"], "2.10")

    def test_acbr_price_is_zero_when_usage_spec_not_matched(self):
        # usageSpecification.id no coincide con usageSpecId del POP → 0 EUR
        self.command._usage_client.get_customer_usage_in_period.return_value = UNMATCHED_USAGES

        self.command.handle()

        kwargs = self._get_acbr_kwargs()
        self.assertEqual(kwargs["tax_excluded"], "0")
        self.assertEqual(kwargs["tax_included"], "0.00")


    def test_usage_is_marked_billed_only_after_customer_bill_creation(self):
        self.price_engine._calculate_taxes.return_value = 21
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES
        sequence = MagicMock()
        sequence.attach_mock(self.command._billing_client.create_customer_bill, "create_bill")
        sequence.attach_mock(self.command._usage_client.update_usage_state, "update_status")

        self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)

        self.assertEqual(["create_bill", "update_status"], [c[0] for c in sequence.mock_calls])
        self.command._usage_client.update_usage_state.assert_called_once_with("usage-1", "billed")
        kwargs = self._get_acbr_kwargs()
        self.assertEqual("10.0", kwargs["tax_excluded"])
        self.assertEqual("12.10", kwargs["tax_included"])
        self.assertEqual("21", kwargs["tax_rate"])

    def test_failed_customer_bill_creation_does_not_mark_usage_billed(self):
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES
        self.command._billing_client.create_customer_bill.side_effect = RuntimeError("bill creation failed")
        with self.assertRaises(RuntimeError):
            self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)
        self.command._usage_client.update_usage_state.assert_not_called()

    def test_failed_rate_creation_does_not_mark_usage_billed(self):
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES
        self.command._billing_client.create_customer_rate.side_effect = RuntimeError("rate creation failed")
        with self.assertRaises(RuntimeError):
            self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)
        self.command._usage_client.update_usage_state.assert_not_called()

    def test_all_matching_documents_are_billed_and_unrelated_documents_are_unchanged(self):
        second_usage = {**REAL_USAGES[0], "id": "usage-2", "usageCharacteristic": [{"name": "mins", "value": 100}]}
        self.command._usage_client.get_customer_usage_in_period.return_value = UNMATCHED_USAGES + REAL_USAGES + [second_usage]
        self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)
        self.assertEqual([call("usage-1", "billed"), call("usage-2", "billed")],
                         self.command._usage_client.update_usage_state.call_args_list)
        self.assertEqual("60.0", self._get_acbr_kwargs()["tax_excluded"])

    def test_usage_with_no_matching_price_remains_unchanged(self):
        self.command._usage_client.get_customer_usage_in_period.return_value = UNMATCHED_USAGES
        self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)
        self.command._usage_client.update_usage_state.assert_not_called()

    def test_missing_usage_id_fails_before_creating_billing_records(self):
        self.command._usage_client.get_customer_usage_in_period.return_value = [
            {key: value for key, value in REAL_USAGES[0].items() if key != "id"},
        ]
        with self.assertRaises(ValueError):
            self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)
        self.command._billing_client.create_customer_rate.assert_not_called()
        self.command._billing_client.create_customer_bill.assert_not_called()
        self.command._usage_client.update_usage_state.assert_not_called()

    def test_multiple_billed_components_for_one_document_use_one_update(self):
        other_price = {**USAGE_POP_WITH_SPEC, "id": "usage-price-2", "price": {"unit": "EUR", "value": 2}}
        product = {**PRODUCT_USAGE_ONLY, "productPrice": [
            {"productOfferingPrice": {"id": USAGE_POP_ID}}, {"productOfferingPrice": {"id": "usage-price-2"}},
        ]}
        self.command._inventory_client.get_price_component.side_effect = [USAGE_POP_WITH_SPEC, other_price]
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES
        self.command._process_product(product, TODAY, refresh_accounting=True)
        self.command._usage_client.update_usage_state.assert_called_once_with("usage-1", "billed")
        prices = [c.kwargs for c in self.command._billing_client.create_customer_rate.call_args_list]
        self.assertEqual([USAGE_POP_ID, "usage-price-2"], [price["priceId"] for price in prices])
        self.assertEqual(["10.0", "40"], [price["tax_excluded"] for price in prices])

    def test_usage_patch_failure_propagates_after_successful_bill_creation(self):
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES
        self.command._usage_client.update_usage_state.side_effect = RuntimeError("usage API unavailable")
        with self.assertRaises(RuntimeError):
            self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)
        self.command._billing_client.create_customer_bill.assert_called_once()

    def test_accounting_is_refreshed_before_querying_usage(self):
        sequence = MagicMock()

        sequence.attach_mock(self.refresh_accounting, "refresh")
        sequence.attach_mock(self.command._usage_client.get_customer_usage_in_period, "query")

        self.command._usage_client.get_customer_usage_in_period.return_value = []
        self.refresh_accounting.side_effect = lambda product: setattr(
            self.command._usage_client.get_customer_usage_in_period, "return_value", REAL_USAGES,
        )

        self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)

        self.assertEqual(["refresh", "query"], [c[0] for c in sequence.mock_calls])
        self.refresh_accounting.assert_called_once_with(PRODUCT_USAGE_ONLY)
        self.assertEqual("10.0", self._get_acbr_kwargs()["tax_excluded"])

    def test_accounting_failure_prevents_usage_query_and_billing(self):
        self.refresh_accounting.side_effect = RuntimeError("accounting unavailable")

        with self.assertRaisesRegex(RuntimeError, "accounting unavailable"):
            self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)

        self.command._usage_client.get_customer_usage_in_period.assert_not_called()
        self.command._billing_client.create_customer_rate.assert_not_called()
        self.command._billing_client.create_customer_bill.assert_not_called()

    def test_no_accounting_refresh_when_usage_period_is_not_due(self):
        self.command._billing_client.get_acbrs.return_value = [ACBR_NOT_EXPIRED]

        self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)

        self.refresh_accounting.assert_not_called()

    def test_product_processing_uses_the_flag_without_querying_the_registry(self):
        self.accounting_enabled.side_effect = AssertionError("Registry checks belong in handle()")
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES

        self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)

        self.accounting_enabled.assert_not_called()
        self.refresh_accounting.assert_called_once_with(PRODUCT_USAGE_ONLY)
        self.command._billing_client.create_customer_bill.assert_called_once()

    def test_no_pull_plugins_still_bills_existing_usage_without_refresh(self):
        self.accounting_enabled.return_value = False
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES

        self.command.handle()

        self.accounting_enabled.assert_called_once_with()
        self.refresh_accounting.assert_not_called()
        self.command._usage_client.get_customer_usage_in_period.assert_called_once()
        self.assertEqual("10.0", self._get_acbr_kwargs()["tax_excluded"])
        self.command._billing_client.create_customer_bill.assert_called_once()
        self.command._usage_client.update_usage_state.assert_called_once_with("usage-1", "billed")

    def test_daily_collection_and_billing_refresh_publish_and_bill_pending_records(self):
        from django.conf import settings
        from wstore.asset_manager.resource_plugins import decorators, plugin
        from wstore.management.commands import accounting_scheduler

        product = {
            **PRODUCT_USAGE_ONLY,
            "relatedParty": [
                {"id": "seller", "role": settings.PROVIDER_ROLE},
                {"id": "buyer", "role": settings.CUSTOMER_ROLE},
            ],
            "realizingService": [{"id": "service-1"}],
        }
        handler = plugin.ServicePlugin(MagicMock(pull_accounting=True))
        handler.get_pending_accounting = MagicMock(side_effect=[
            [{"date": "2026-03-01T12:00:00Z", "unit": "mins", "value": "20"}],
            [{"date": "2026-03-31T12:00:00Z", "unit": "mins", "value": "10"}],
        ])
        specification_id = USAGE_POP_WITH_SPEC["usageSpecId"]
        handler._get_usage_prices = MagicMock(return_value={specification_id: {"mins"}})
        handler._get_usage_specification = MagicMock(return_value={
            "id": specification_id, "specCharacteristic": [{"name": "mins"}],
        })
        documents = []

        with ExitStack() as stack:
            inventory = stack.enter_context(patch.object(decorators, "InventoryClient")).return_value
            inventory.get_service.return_value = {"id": "service-1"}

            stack.enter_context(patch.object(decorators, "load_inventory_plugin_module", return_value=handler))
            stack.enter_context(patch.object(decorators, "Organization"))

            orders = stack.enter_context(patch.object(decorators, "Order"))
            order = orders.get_by_product_id.return_value
            order.get_product_contract.return_value.product_id = PRODUCT_ID

            plugin_inventory = stack.enter_context(patch.object(plugin, "InventoryClient")).return_value
            plugin_inventory.get_product.side_effect = AssertionError("The product is already supplied")

            stack.enter_context(patch.object(plugin, "get_operator_party_roles", return_value=[]))
            stack.enter_context(patch.object(plugin, "normalize_party_ref", side_effect=dict))

            usage_api = stack.enter_context(patch.object(plugin, "UsageClient")).return_value
            usage_api.create_usage.side_effect = lambda document: documents.append(
                {**document, "id": f"usage-{len(documents) + 1}"},
            )

            collector = accounting_scheduler.Command()
            collector._catalog = MagicMock()
            collector._catalog.get_price.return_value = USAGE_POP_WITH_SPEC

            collector._process_product(product)

            self.assertEqual(1, len(documents))
            self.command._billing_client.create_customer_bill.assert_not_called()

            self.refresh_accounting.side_effect = decorators.on_usage_refreshed
            self.command._billing_client.get_acbrs.return_value = []
            self.command._usage_client.get_customer_usage_in_period.side_effect = lambda *args: list(documents)

            self.command._process_product(
                product,
                datetime.datetime(2026, 4, 1, tzinfo=datetime.timezone.utc),
                refresh_accounting=True,
            )

        self.assertEqual(2, len(documents))
        self.assertEqual(2, handler.get_pending_accounting.call_count)
        self.assertEqual("15.0", self._get_acbr_kwargs()["tax_excluded"])
        self.command._billing_client.create_customer_bill.assert_called_once()
        self.assertEqual([call("usage-1", "billed"), call("usage-2", "billed")],
                         self.command._usage_client.update_usage_state.call_args_list)

    def test_monthly_charge_includes_every_daily_usage_document(self):
        usages = [
            {**REAL_USAGES[0], "id": f"usage-day-{day}",
             "usageDate": f"2026-03-{day:02d}T12:00:00Z",
             "usageCharacteristic": [{"name": "mins", "value": "20"}]}
            for day in range(1, 32)
        ]
        self.command._usage_client.get_customer_usage_in_period.return_value = usages
        self.command._billing_client.get_acbrs.return_value = []
        self.price_engine._calculate_taxes.return_value = 21

        with patch.object(self.price_engine, "calculate_prices", wraps=self.price_engine.calculate_prices) as calculate:
            self.command._process_product(
                PRODUCT_USAGE_ONLY,
                datetime.datetime(2026, 4, 1, tzinfo=datetime.timezone.utc),
                refresh_accounting=True,
            )

        self.command._usage_client.get_customer_usage_in_period.assert_called_once_with(
            PRODUCT_ID, "2026-03-01T00:00:00Z", "2026-04-01T00:00:00Z",
        )
        calculate.assert_called_once()
        self.assertIs(usages, calculate.call_args.kwargs["usage"])
        kwargs = self._get_acbr_kwargs()
        self.assertEqual("310.0", kwargs["tax_excluded"])
        self.assertEqual("375.10", kwargs["tax_included"])
        self.command._billing_client.create_customer_bill.assert_called_once()
        self.assertEqual([call(usage["id"], "billed") for usage in usages],
                         self.command._usage_client.update_usage_state.call_args_list)

    def test_real_usage_client_patches_only_status_without_changing_documents(self):
        from wstore.charging_engine.accounting.usage_client import UsageClient

        usages = [
            {**deepcopy(REAL_USAGES[0]), "ratedProductUsage": [{"productRef": {"id": PRODUCT_ID}}]},
            {**deepcopy(REAL_USAGES[0]), "id": "usage-2"},
        ]
        original = deepcopy(usages)
        self.command._usage_client = UsageClient()
        with patch.object(self.command._usage_client, "get_customer_usage_in_period", return_value=usages), \
                patch.object(self.command._usage_client, "_patch_usage") as patch_usage:
            self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)
        self.assertEqual([call("usage-1", {"status": "billed"}), call("usage-2", {"status": "billed"})],
                         patch_usage.call_args_list)
        self.assertEqual(original, usages)

    def test_documents_for_omitted_price_components_remain_unchanged(self):
        excluded_price = {**USAGE_POP_WITH_SPEC, "id": "excluded-price", "usageSpecId": "excluded-spec",
                          "prodSpecCharValueUse": [
                              {"name": "plan", "productSpecCharacteristicValue": [{"value": "premium"}]}]}
        product = {**PRODUCT_USAGE_ONLY, "productPrice": [
            {"productOfferingPrice": {"id": USAGE_POP_ID}}, {"productOfferingPrice": {"id": "excluded-price"}},
        ]}
        excluded_usage = {**REAL_USAGES[0], "id": "excluded-usage", "usageSpecification": {"id": "excluded-spec"}}
        other_metric = {**REAL_USAGES[0], "id": "other-metric",
                        "usageCharacteristic": [{"name": "requests", "value": "100"}]}
        self.command._inventory_client.get_price_component.side_effect = [USAGE_POP_WITH_SPEC, excluded_price]
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES + [excluded_usage, other_metric]

        self.command._process_product(product, TODAY, refresh_accounting=True)

        self.command._billing_client.create_customer_rate.assert_called_once()
        self.command._usage_client.update_usage_state.assert_called_once_with("usage-1", "billed")

    def test_missing_id_in_later_matching_document_fails_before_billing(self):
        self.command._usage_client.get_customer_usage_in_period.return_value = REAL_USAGES + [
            {key: value for key, value in REAL_USAGES[0].items() if key != "id"},
        ]
        with self.assertRaises(ValueError):
            self.command._process_product(PRODUCT_USAGE_ONLY, TODAY, refresh_accounting=True)
        self.command._billing_client.create_customer_rate.assert_not_called()
        self.command._billing_client.create_customer_bill.assert_not_called()
        self.command._usage_client.update_usage_state.assert_not_called()
