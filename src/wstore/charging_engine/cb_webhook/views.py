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

import json
from datetime import datetime, timezone
from logging import getLogger

from pymongo.errors import DuplicateKeyError

from wstore.store_commons.resource import Resource
from wstore.store_commons.utils.http import build_response
from wstore.store_commons.database import get_database_connection

logger = getLogger("wstore.charging_engine.cb_webhook")


class CBListener(Resource):

    def create(self, request):
        logger.debug(f"Received CustomerBill webhook notification")
        db = get_database_connection()

        data = json.loads(request.body)
        customer_bill = data["event"]["customerBill"]
        logger.debug(f"Customer bill: {customer_bill}")

        if customer_bill["state"].lower() == "settled":
            cb_id = customer_bill["id"]
            # TMForum may deliver the same event once per registered hub. The queue
            # entry is the claim: it is kept (pending -> processing -> done) until it
            # expires, so any further delivery of the same bill is a no-op.
            try:
                result = db.wstore_cb_queue.update_one(
                    {"cb_id": cb_id},
                    {"$setOnInsert": {
                        "cb_id": cb_id,
                        "state": "pending",
                        "in_queue": False,
                        "received_at": datetime.now(timezone.utc),
                    }},
                    upsert=True,
                )
                queued = result.upserted_id is not None
            except DuplicateKeyError:
                # A concurrent delivery of the same bill won the upsert race
                queued = False

            if queued:
                logger.info(f"Queued customer bill {cb_id} for processing")
            else:
                logger.debug(f"Duplicate notification for bill {cb_id} ignored")

        return build_response(request, 200, "OK")
