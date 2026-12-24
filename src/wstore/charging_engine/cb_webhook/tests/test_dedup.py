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

import copy
import json
import threading
from types import SimpleNamespace

from bson import ObjectId
from django.test import RequestFactory, SimpleTestCase
from mock import MagicMock, patch
from pymongo.errors import DuplicateKeyError

from wstore.charging_engine.cb_webhook import cb_workers_service, views
from wstore.charging_engine.cb_webhook.cb_workers_service import CBWorkersService
from wstore.charging_engine.cb_webhook.views import CBListener
from wstore.ordering import ordering_management
from wstore.ordering.errors import OrderingError

_MISSING = object()


def _matches(doc, query):
    for key, cond in query.items():
        if key == "$or":
            if not any(_matches(doc, sub) for sub in cond):
                return False
            continue

        value = doc.get(key, _MISSING)
        if isinstance(cond, dict):
            for op, arg in cond.items():
                if op == "$ne":
                    if value is not _MISSING and value == arg:
                        return False
                elif op == "$in":
                    normalized = None if value is _MISSING else value
                    if normalized not in arg:
                        return False
                else:
                    raise NotImplementedError(op)
        elif value is _MISSING or value != cond:
            return False
    return True


class FakeCBQueue:
    """Thread-safe in-memory subset of a MongoDB collection with a unique cb_id index"""

    def __init__(self):
        self.docs = []
        self._lock = threading.Lock()

    def _check_unique(self, doc):
        if any(d["cb_id"] == doc.get("cb_id") and d["_id"] != doc["_id"] for d in self.docs):
            raise DuplicateKeyError("E11000 duplicate key cb_id")

    def update_one(self, query, update, upsert=False):
        with self._lock:
            for doc in self.docs:
                if _matches(doc, query):
                    doc.update(update.get("$set", {}))
                    return SimpleNamespace(matched_count=1, upserted_id=None)

            if not upsert:
                return SimpleNamespace(matched_count=0, upserted_id=None)

            doc = {"_id": ObjectId()}
            doc.update({k: v for k, v in query.items() if not isinstance(v, dict)})
            doc.update(update.get("$setOnInsert", {}))
            doc.update(update.get("$set", {}))
            self._check_unique(doc)
            self.docs.append(doc)
            return SimpleNamespace(matched_count=0, upserted_id=doc["_id"])

    def update_many(self, query, update):
        with self._lock:
            count = 0
            for doc in self.docs:
                if _matches(doc, query):
                    doc.update(update.get("$set", {}))
                    count += 1
            return SimpleNamespace(modified_count=count)

    def find_one_and_update(self, query, update, sort=None):
        with self._lock:
            for doc in sorted(self.docs, key=lambda d: d["_id"]):
                if _matches(doc, query):
                    before = copy.deepcopy(doc)
                    doc.update(update.get("$set", {}))
                    return before
            return None

    def delete_one(self, query):
        with self._lock:
            for doc in self.docs:
                if _matches(doc, query):
                    self.docs.remove(doc)
                    return SimpleNamespace(deleted_count=1)
            return SimpleNamespace(deleted_count=0)

    def insert_raw(self, doc):
        with self._lock:
            doc = dict(doc, _id=ObjectId())
            self.docs.append(doc)
            return doc

    def find(self, query=None):
        with self._lock:
            return [copy.deepcopy(d) for d in self.docs if _matches(d, query or {})]


class CBWebhookDeduplicationTestCase(SimpleTestCase):
    """Duplicated CustomerBill deliveries (one per TMForum hub) must run renewal hooks once"""

    BILL = "urn:ngsi-ld:customer-bill:renewal-1"

    def setUp(self):
        self.queue = FakeCBQueue()
        db = SimpleNamespace(wstore_cb_queue=self.queue)
        for module in (views, cb_workers_service):
            patcher = patch.object(module, "get_database_connection", return_value=db)
            patcher.start()
            self.addCleanup(patcher.stop)

        billing = patch.object(cb_workers_service, "BillingClient")
        billing.start().return_value.get_customer_bill.return_value = {"state": "settled"}
        self.addCleanup(billing.stop)

        # Route the settled bill through the real renewal branch of complete_cb_webhook
        for name in ("get_database_connection", "Order", "BillingClient", "OrderingClient", "on_product_renewal"):
            patcher = patch.object(ordering_management, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.order = MagicMock(pk=ObjectId(), order_id="order-1")
        self.contract = MagicMock(product_id="product-1")
        self.order.get_product_contract.return_value = self.contract
        self.Order.get_by_customer_bill_id.side_effect = OrderingError("Order not found.")
        self.Order.get_by_product_id.return_value = self.order
        self.BillingClient.return_value.get_product_id_by_cb.return_value = "product-1"

        self.service = CBWorkersService()
        self.factory = RequestFactory()

    def _notify(self, cb_id=BILL, state="settled"):
        payload = {
            "eventType": "CustomerBillStateChangeEvent",
            "event": {"customerBill": {"id": cb_id, "state": state}},
        }
        request = self.factory.post(
            "/charging/webhook/customerBill/notify", data=json.dumps(payload), content_type="application/json"
        )
        response = CBListener(permitted_methods=("POST",)).create(request)
        self.assertEqual(response.status_code, 200)

    def _drain(self):
        while True:
            task = self.service._claim_next()
            if task is None:
                return
            self.service._process_task(task)

    def _entries(self):
        return self.queue.find({"cb_id": self.BILL})

    def test_sequential_duplicate_deliveries_run_renewal_once(self):
        for _ in range(5):
            self._notify()
        self.assertEqual(len(self._entries()), 1)

        self._drain()

        self.on_product_renewal.assert_called_once_with(self.order, self.contract, self.BILL)
        [entry] = self._entries()
        self.assertEqual(entry["state"], "done")
        self.assertFalse(entry["in_queue"])
        self.assertIn("expireAt", entry)

    def test_concurrent_duplicate_deliveries_run_renewal_once(self):
        threads_count = 20
        barrier = threading.Barrier(threads_count)
        errors = []

        def deliver():
            try:
                barrier.wait()
                self._notify()
            except Exception as e:  # pragma: no cover - surfaced through the assertion below
                errors.append(e)

        threads = [threading.Thread(target=deliver) for _ in range(threads_count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        self.assertEqual(len(self._entries()), 1)

        self._drain()
        self.on_product_renewal.assert_called_once_with(self.order, self.contract, self.BILL)

    def test_duplicates_arriving_while_processing_are_ignored(self):
        self._notify()
        task = self.service._claim_next()
        self.assertEqual(self._entries()[0]["state"], "processing")

        with self.assertLogs("wstore.charging_engine.cb_webhook", level="DEBUG") as logs:
            self._notify()
        self.assertTrue(any("Duplicate notification for bill" in line for line in logs.output))

        self.service._process_task(task)
        self._drain()
        self.on_product_renewal.assert_called_once()

    def test_delivery_after_done_within_window_is_ignored(self):
        self._notify()
        self._drain()
        self._notify()
        self._drain()

        self.on_product_renewal.assert_called_once()
        self.assertEqual(len(self._entries()), 1)
        self.assertEqual(self._entries()[0]["state"], "done")

    def test_delivery_after_expiration_is_processed_again(self):
        self._notify()
        self._drain()
        # Simulate the TTL index removing the done entry
        self.queue.delete_one({"cb_id": self.BILL})

        self._notify()
        self._drain()

        self.assertEqual(self.on_product_renewal.call_count, 2)

    def test_failed_processing_keeps_entry_and_duplicates_do_not_retry(self):
        self.on_product_renewal.side_effect = RuntimeError("renewal failed")
        self._notify()
        with self.assertLogs("wstore.charging_engine.cb_workers_service", level="ERROR"):
            self._drain()

        [entry] = self._entries()
        self.assertEqual(entry["state"], "failed")
        self.assertFalse(entry["in_queue"])
        self.assertIn("expireAt", entry)

        # A duplicate delivery is not used as a retry mechanism
        self._notify()
        self._drain()
        self.on_product_renewal.assert_called_once()
        self.assertEqual(len(self._entries()), 1)

    def test_failed_entry_is_not_recovered_at_startup(self):
        self.on_product_renewal.side_effect = RuntimeError("renewal failed")
        self._notify()
        with self.assertLogs("wstore.charging_engine.cb_workers_service", level="ERROR"):
            self._drain()

        with patch.object(cb_workers_service.threading, "Thread"):
            self.service.start()
        self._drain()

        self.on_product_renewal.assert_called_once()
        self.assertEqual(self._entries()[0]["state"], "failed")

    def test_locked_bill_keeps_entry_and_is_retried(self):
        self.service.om.complete_cb_webhook = MagicMock(side_effect=[{"locked": True}, None])
        self._notify()

        task = self.service._claim_next()
        self.service._process_task(task)

        # The entry is kept as processing and the task is retried from memory
        [entry] = self._entries()
        self.assertEqual(entry["state"], "processing")
        self.assertIsNone(self.service._claim_next())
        self._notify()
        self.assertEqual(len(self._entries()), 1)

        self.service._process_task(self.service.cb_queue.get_nowait())

        self.assertEqual(self.service.om.complete_cb_webhook.call_count, 2)
        self.assertEqual(self._entries()[0]["state"], "done")

    def test_pre_upgrade_entries_without_state_are_processed(self):
        self.queue.insert_raw({"cb_id": self.BILL})
        self.queue.insert_raw({"cb_id": "legacy-in-queue", "in_queue": True})
        self.BillingClient.return_value.get_product_id_by_cb.side_effect = (
            lambda cb_id: "product-1" if cb_id == self.BILL else None
        )

        # Startup recovery moves entries claimed before the restart back to pending
        with patch.object(cb_workers_service.threading, "Thread"):
            self.service.start()
        self._drain()

        self.on_product_renewal.assert_called_once_with(self.order, self.contract, self.BILL)
        self.assertEqual({e["state"] for e in self.queue.find()}, {"done"})

    def test_startup_recovers_processing_entries(self):
        self._notify()
        self.service._claim_next()
        self.assertIsNone(self.service._claim_next())

        with patch.object(cb_workers_service.threading, "Thread"):
            self.service.start()
        [entry] = self._entries()
        self.assertEqual(entry["state"], "pending")
        self.assertFalse(entry["in_queue"])

        self._drain()
        self.on_product_renewal.assert_called_once()

    def test_upsert_race_on_unique_index_is_treated_as_duplicate(self):
        with patch.object(self.queue, "update_one", side_effect=DuplicateKeyError("E11000")):
            self._notify()
        self.assertEqual(self._entries(), [])

    def test_bill_that_is_not_settled_is_discarded_and_can_be_notified_again(self):
        get_bill = cb_workers_service.BillingClient.return_value.get_customer_bill
        get_bill.return_value = {"state": "new"}

        self._notify()
        self._drain()

        self.on_product_renewal.assert_not_called()
        self.assertEqual(self._entries(), [])

        get_bill.return_value = {"state": "settled"}
        self._notify()
        self._drain()

        self.on_product_renewal.assert_called_once()

    def test_unknown_bill_is_discarded(self):
        cb_workers_service.BillingClient.return_value.get_customer_bill.return_value = None

        self._notify()
        self._drain()

        self.on_product_renewal.assert_not_called()
        self.assertEqual(self._entries(), [])


class CBQueueIndexesTestCase(SimpleTestCase):
    def setUp(self):
        from wstore.apps import WstoreConfig
        import wstore

        self.config = WstoreConfig("wstore", wstore)
        self.queue = MagicMock()
        self.queue.index_information.return_value = {"_id_": {}}
        db = SimpleNamespace(wstore_cb_queue=self.queue)
        patcher = patch("wstore.store_commons.database.get_database_connection", return_value=db)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_removes_duplicates_and_creates_unique_and_ttl_indexes(self):
        ids = [ObjectId() for _ in range(3)]
        self.queue.aggregate.return_value = [{"_id": "bill-1", "ids": [ids[2], ids[0], ids[1]], "count": 3}]
        self.queue.delete_many.return_value = SimpleNamespace(deleted_count=2)

        self.config._create_cb_queue_indexes()

        self.queue.delete_many.assert_called_once_with({"_id": {"$in": [ids[1], ids[2]]}})
        self.queue.create_index.assert_any_call([("cb_id", 1)], name="cb_queue_cb_id_unique_idx", unique=True)
        self.queue.create_index.assert_any_call(
            [("expireAt", 1)], name="cb_queue_expire_at_ttl_idx", expireAfterSeconds=0
        )

    def test_index_failure_is_logged_and_does_not_block_startup(self):
        self.queue.aggregate.return_value = []
        self.queue.create_index.side_effect = [RuntimeError("E11000 duplicate key"), None]

        with self.assertLogs("wstore.default_logger", level="WARNING"):
            self.config._create_cb_queue_indexes()

        # The TTL index is still attempted
        self.assertEqual(self.queue.create_index.call_count, 2)

    def test_existing_indexes_are_not_recreated(self):
        self.queue.index_information.return_value = {
            "cb_queue_cb_id_unique_idx": {}, "cb_queue_expire_at_ttl_idx": {},
        }
        self.config._create_cb_queue_indexes()
        self.queue.aggregate.assert_not_called()
        self.queue.create_index.assert_not_called()
