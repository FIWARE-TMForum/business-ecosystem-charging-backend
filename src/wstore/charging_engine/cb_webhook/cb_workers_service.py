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

import queue
import time
import threading
from datetime import datetime, timedelta, timezone
from logging import getLogger
import requests
import settings

from wstore.ordering.ordering_management import OrderingManager
from wstore.store_commons.database import get_database_connection
from wstore.charging_engine.charging.billing_client import BillingClient

logger = getLogger("wstore.charging_engine.cb_workers_service")


class CBWorkersService:

    def __init__(self):
        self.om = OrderingManager()
        self.workers = []
        self.num_workers = 3
        self.cb_queue = queue.Queue(maxsize=100)
        self.db = get_database_connection()

    def listen(self):
        payload = {
            "callback": f"{settings.LOCAL_SITE}charging/webhook/customerBill/notify",
            "query": "eventType=CustomerBillStateChangeEvent"
        }
        max_retries = 10
        for attempt in range(1, max_retries + 1):
            try:
                result = requests.post(f"{settings.BILLING}/hub", json=payload, verify=settings.VERIFY_REQUESTS)
                if result.status_code == 201 or result.status_code == 409:
                    logger.info(f"start listening to {settings.BILLING}")
                    return
                logger.warning(f"Attempt {attempt}/{max_retries}: customerBill API returned {result.status_code}")
            except requests.exceptions.RequestException as e:
                logger.warning(f"Attempt {attempt}/{max_retries}: customerBill API not reachable: {e}")
            if attempt < max_retries:
                time.sleep(5)
        raise RuntimeError("customerBill API is not available after 10 attempts, charging cannot start")

    def _worker_loop(self):
        while True:
            task = self.cb_queue.get()
            self._process_task(task)

    def _process_task(self, task):
        logger.info(f"[{threading.current_thread().name}] Processing {task['cb_id']}")

        try:
            if not self._is_settled(task['cb_id']):
                # Forget it, so that a later genuine notification is not taken as a duplicate
                logger.warning("Customer bill %s is not settled, notification discarded", task['cb_id'])
                self.db.wstore_cb_queue.delete_one({"_id": task["_id"]})
                return
            result = self.om.complete_cb_webhook(task['cb_id'])
        except Exception:
            logger.exception("Customer bill %s notification processing failed", task['cb_id'])
            # Failures are not retried automatically. Keep the entry (state "failed")
            # until it expires so duplicate deliveries of the bill are still ignored.
            self._finish(task, "failed")
            return

        if result and result.get("locked", False):
            try:
                self.cb_queue.put_nowait(task)
                logger.debug(f"[{threading.current_thread().name}] Re-enqueued {task['cb_id']} for retry")
            except queue.Full:
                self.db.wstore_cb_queue.update_one(
                    {"_id": task["_id"]},
                    {"$set": {"state": "pending", "in_queue": False}}
                )
                logger.warning(f"[{threading.current_thread().name}] Queue full, unmarked {task['cb_id']} for retry")
        else:
            self._finish(task, "done")
            logger.info(f"[{threading.current_thread().name}] Completed {task['cb_id']}")

    def _is_settled(self, cb_id):
        bill = BillingClient().get_customer_bill(cb_id)
        return bill is not None and str(bill.get("state", "")).lower() == "settled"

    def _finish(self, task, state):
        # Keep the entry as a short-lived claim so duplicate deliveries are ignored;
        # the TTL index on expireAt removes it afterwards.
        expire_at = datetime.now(timezone.utc) + timedelta(seconds=settings.CB_WEBHOOK_DEDUP_WINDOW)
        self.db.wstore_cb_queue.update_one(
            {"_id": task["_id"]},
            {"$set": {"state": state, "in_queue": False, "expireAt": expire_at}}
        )

    def _claim_next(self):
        # Entries created before the state field existed have no state: treat as pending
        return self.db.wstore_cb_queue.find_one_and_update(
            {"state": {"$in": ["pending", None]}, "in_queue": {"$ne": True}},
            {"$set": {"state": "processing", "in_queue": True}},
            sort=[("_id", 1)]
        )

    def _carrier_loop(self):
        while True:
            task = self._claim_next()
            if task:
                self.cb_queue.put(task)
                logger.debug(f"Carrier moved {task['cb_id']} to queue")
            else:
                time.sleep(0.5)

    def start(self):
        # Entries claimed before a crash or restart are picked up again
        recovered = self.db.wstore_cb_queue.update_many(
            {"$or": [{"in_queue": True}, {"state": "processing"}]},
            {"$set": {"state": "pending", "in_queue": False}}
        )
        if recovered.modified_count > 0:
            logger.info(f"Recovered {recovered.modified_count} pending items from previous crash")

        for i in range(self.num_workers):
            worker = threading.Thread(target=self._worker_loop, name=f"CB_Worker-{i}", daemon=True)
            worker.start()
            self.workers.append(worker)
            logger.info(f"Started {worker.name}")

        carrier = threading.Thread(target=self._carrier_loop, name="CB_Carrier", daemon=True)
        carrier.start()
        logger.info(f"Started {carrier.name}")
