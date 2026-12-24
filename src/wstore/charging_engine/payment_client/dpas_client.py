# -*- coding: utf-8 -*-

# Copyright (c) 2026 Future Internet Consulting and Development Solutions S.L.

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

import hashlib
import hmac
from wstore.charging_engine.payment_client.payment_client import PaymentClient
from wstore.ordering.errors import PaymentError
from django.conf import settings

import os
import requests
import jwt
import uuid

from decimal import Decimal
from logging import getLogger

logger = getLogger("wstore.default_logger")

DPAS_CLIENT_API_URL = os.environ.get("BAE_CB_DPAS_CLIENT_API_URL", "https://dpas-sbx.egroup.hu/api/payment-start")

class DpasClient(PaymentClient):
    NAME = "dpas"
    _checkout_url = None

    def __init__(self, order):
        self._order = order
        self.api_url = DPAS_CLIENT_API_URL 

    def start_redirection_payment(self, transactions):
        logger.debug(f"Using DPAS : {self.api_url}")

        payment_items = []
        for t in transactions:
            payment_item = {
                "productProviderExternalId": t["provider"], # This is the provider party ID
                "currency": t.get("currency", "EUR"),
                "productProviderSpecificData": {},
                "paymentItemExternalId" : t["billId"], # this is the ID of the customer bill
                "recurring": t["recurring"],
                **({ "amount": float(t['price'])} if t['price'] else {})
            }

            payment_items.append(payment_item)

        redirect_uri = settings.SITE
        if redirect_uri[-1] != "/":
            redirect_uri += "/"

        logger.debug("order reference: %s", self._order.order_id)
        success_sig = hmac.new(self._order.hash_key, f"client=dpas&action=accept&ref={str(self._order.order_id)}".encode() , hashlib.sha256).hexdigest()
        cancel_sig = hmac.new(self._order.hash_key, f"client=dpas&action=cancel&ref={str(self._order.order_id)}".encode() , hashlib.sha256).hexdigest()

        redirect_uri += "checkout?client=dpas"
        success_url = redirect_uri + "&action=accept&ref=" + str(self._order.order_id) + "&sig=" + success_sig
        cancel_url = redirect_uri + "&action=cancel&ref=" + str(self._order.order_id) + "&sig=" + cancel_sig

        payload = {
            "baseAttributes": {
                "externalId": str(self._order.order_id),  ## Use the raw order ID
                "customerOrganizationId": str(self._order.owner_organization.actor_id), ## Use the organization Party ID
                "invoiceId": "invoice id", #
                "paymentItems": payment_items
            },
            "customerId": str(self._order.customer.userprofile.actor_id), ## Use the user Party ID
            "processSuccessUrl": success_url,
            "processErrorUrl": cancel_url,
            "responseUrlJwtQueryName": "jwt"
        }

        headers = {
            "Authorization": "Bearer " + self._order.customer.userprofile.access_token
        }

        try:
            logger.debug(f"Contacting DPAS with payload: {payload}")

            response = requests.post(self.api_url, json=payload, headers=headers)
            response.raise_for_status()
            self._checkout_url = response.json()["redirectUrl"]
            # self._checkout_url = "http://example.com"
            return self._checkout_url
        except Exception as e:
            logger.debug(f"Error contacting payment API: {e}")
            raise PaymentError(f"Failed to initiate DPAS payment: {str(e)}") from e

    #TODO: change the return values in other payment_clients when we start using it.
    def end_redirection_payment(self, **kwargs):
        token = kwargs.get("jwt", None)
        logger.debug("end redirecting...")
        pre_auth_id = None
        if token is not None:
            unverified_header = jwt.get_unverified_header(token)
            algorithm = unverified_header['alg']
            try:
                # decode() throws a exception, so it will not set the order as failed. This is a desired behaviour
                decoded = jwt.decode(token, settings.DPAS_KEY, algorithms=[algorithm])
            except:
                logger.error("dpas decode failed")
                raise PaymentError("DPAS sign is incorrect")
            pre_auth_id = decoded.get('paymentPreAuthorizationExternalId')
            logger.debug("finish end redirection with: " + str(pre_auth_id))

            if self._order.order_id != decoded.get('paymentExternalId'):
                logger.error(f"Error order id: {self._order.order_id}, order ref: {decoded.get('paymentExternalId')}")
                raise PaymentError('DPAS redirection was manipulated')

        return ([pre_auth_id] if pre_auth_id else []), decoded['payoutList']

    def refund(self, sale_id):
        pass

    def check_payment_status(self, payment_reference):
        raise NotImplementedError("DPAS payment status is managed externally by payment-scheduler")

    def charge_recurring(self, cb, record, pre_auth_id, amount, currency):
        raise NotImplementedError("DPAS recurring charges are managed externally by payment-scheduler")

    def get_checkout_url(self):
        return self._checkout_url
