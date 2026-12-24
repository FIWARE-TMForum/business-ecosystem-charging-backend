# -*- coding: utf-8 -*-

# Copyright (c) 2015 - 2016 CoNWeT Lab., Universidad Politécnica de Madrid
# Copyright (c) 2021 Future Internet Consulting and Development Solutions S.L.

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
from logging import getLogger

import requests
from django.conf import settings
from requests.exceptions import RequestException

from wstore.admin.users.notification_handler import NotificationsHandler
from wstore.charging_engine.charging.billing_client import BillingClient
from wstore.asset_manager.resource_plugins.decorators import (
    on_product_activation,
    on_product_renewal,
)
from wstore.charging_engine.charging_engine import ChargingEngine
from wstore.ordering.errors import OrderingError
from wstore.ordering.inventory_client import InventoryClient
from wstore.ordering.models import Contract, Order, PaymentRecord
from wstore.ordering.ordering_client import OrderingClient
from wstore.store_commons.rollback import rollback
from wstore.store_commons.utils.url import get_service_url
from wstore.store_commons.database import get_database_connection

logger = getLogger("wstore.default_logger")


class OrderingManager:
    def __init__(self):
        self._customer = None
        self.ordering_client = OrderingClient()

    def _download(self, url, element, item_id):
        r = requests.get(url, verify=settings.VERIFY_REQUESTS)

        if r.status_code != 200:
            logger.error(f"The {element} specified in order item {item_id} does not exist")
            raise OrderingError(f"The {element} specified in order item {item_id} does not exist")

        return r.json()

    def _get_offering_info(self, item):
        # Download related product offering and product specification
        offering_id = item["productOffering"]["href"]
        offering_url = get_service_url("catalog", f"/productOffering/{offering_id}")

        offering_info = self._download(offering_url, "product offering", item["id"])
        return offering_info

    def _get_mode(self, offering_info):
        if "productOfferingTerm" in offering_info:
            for term in offering_info["productOfferingTerm"]:
                if "name" in term and "description" in term and term["name"].lower() == "procurement":
                    return term["description"].lower()

    def _filter_item(self, item):
        # Get the product offering
        offering_info = self._get_offering_info(item)

        product_price = None
        if "itemTotalPrice" in item and len(item["itemTotalPrice"]) > 0 and "productOfferingPrice" in item["itemTotalPrice"][0]:
            product_price = item["itemTotalPrice"][0]["productOfferingPrice"]

        # Check if the product price has not been included but must
        if product_price is None and len(offering_info.get("productOfferingPrice", [])):
            raise OrderingError(f"The price model has not been included for productOrderItem {item['id']}")

        if product_price is not None:
            o_prices = [op for op in offering_info.get("productOfferingPrice", []) if op["id"] == product_price["id"]]
            if len(o_prices) == 0:
                raise OrderingError(f"The product price included in productOrderItem {item['id']} does not match with any of the prices included in the related offering")

        mode = self._get_mode(offering_info)
        if mode is None:
            mode = "manual"
        elif mode not in ["manual", "payment-automatic", "automatic"]:
            raise OrderingError(f"The procurement mode {mode} is not supported")

        # Download the POP if the offering is not free
        offering_pricing = None
        if product_price is not None:
            price_url = get_service_url("catalog", f"/productOfferingPrice/{product_price['id']}")
            offering_pricing = self._download(price_url, "product offering price", product_price["id"])

        if (offering_pricing is not None and "priceType" in offering_pricing and offering_pricing["priceType"].lower() == "custom") or \
                mode == "manual":

            return None, offering_info, mode

        if product_price is None:
            product_price = {}

        return Contract(
            item_id=item["id"],
            pricing_model=product_price,
            offering=offering_info["id"],
            options=item.get("product", {}).get("productCharacteristic", []),
        ), offering_info, mode

    def _get_billing_address(self, billing_account):
        # Download BillingAccount
        account = None
        try:
            billing_client = BillingClient()
            account = billing_client.get_billing_account(billing_account["id"])
        except Exception as e:
            logger.error("Error retriving billing account {}".format(str(e)))
            raise OrderingError("Invalid billing account, billing account could not be loaded")

        if not "contact" in account or len(account["contact"]) == 0:
            logger.error("Provided Billing Account does not contain a Postal Address")
            raise OrderingError("Provided Billing Account does not contain a Postal Address")

        postal_addresses = [
            contactMedium
            for contactMedium in account["contact"][0].get("contactMedium") or []
            if contactMedium.get("mediumType") == "PostalAddress"
        ]

        if len(postal_addresses) != 1:
            logger.error("Provided Billing Account does not contain a Postal Address")
            raise OrderingError("Provided Billing Account does not contain a Postal Address")

        postal_address = postal_addresses[0].get("characteristic") or {}

        return {
            "street": (postal_address.get("street1") or "") + "\n" + (postal_address.get("street2") or ""),
            "postal": postal_address.get("postCode", ""),
            "city": postal_address.get("city", ""),
            "province": postal_address.get("stateOrProvince", ""),
            "country": postal_address.get("country", ""),
        }

    def _terms_found(self, offering_info):
        expected_terms = ["procurement"]
        found = False
        if "productOfferingTerm" in offering_info:
            for term in offering_info["productOfferingTerm"]:
                if (term.get("name") or "").lower() not in expected_terms:
                    found = True
                    break

        return found

    def _filter_add_items(self, items):
        process_items = []
        offering_names = []
        for item in items:
            new_contract, offering_info, mode = self._filter_item(item)
            offering_names.append(offering_info.get("name", ""))
            if new_contract is not None:
                process_items.append({
                    'item': item,
                    'offering_info': offering_info,
                    'contract': new_contract,
                    'mode': mode
                })

        return process_items, offering_names

    def _process_add_items(self, item_info, order, description, terms_accepted):
        order_id = order["id"]
        billing_account = order["billingAccount"]

        terms_found = False
        new_contracts = []
        for item in item_info:
            terms_found = terms_found or self._terms_found(item["offering_info"])
            new_contracts.append(item["contract"])

        if terms_found and not terms_accepted:
            logger.error("Terms and conditions of the offering not accepted")
            raise OrderingError("You must accept the terms and conditions of the offering to acquire it")

        current_org = self._customer.userprofile.current_organization
        order_obj = Order.objects.create(
            order_id=order_id,
            customer=self._customer,
            owner_organization=current_org,
            date=datetime.datetime.utcnow(),
            state="pending",
            tax_address=self._get_billing_address(billing_account),
            contracts=new_contracts,
            description=description,
        )

        logger.info("Order model created in the database")

        self.rollback_logger["models"].append(order_obj)

        charging_engine = ChargingEngine(order_obj)
        return charging_engine.resolve_charging(raw_order=order)

    def _get_existing_contract(self, inv_client, product_id):
        logger.debug("get existing contract")
        # Get product info
        raw_product = inv_client.get_product(product_id)
        if raw_product["status"].lower() != "active":
            raise OrderingError("It is not possible to modify a product without been activated previously")
        logger.debug(f"raw product name: {raw_product['name']}")

        # Get related order
        order = Order.get_by_product_id(product_id)

        # Get the existing contract
        contract = order.get_product_contract(product_id)

        # TODO: Process pay per use case
        # TODO: uncomment this snippet when recurring support is needed. SRS
        # if "subscription" in contract.pricing_model:
        #     # Check if there are a pending subscription (pending recurring)
        #     now = datetime.utcnow()

        #     for subs in contract.pricing_model["subscription"]:
        #         timedelta = subs["renovation_date"] - now
        #         if timedelta.days > 0:
        #             logger.error(f"Subscription for {product_id} has not expired yet")
        #             raise OrderingError(
        #                 "You cannot modify a product with a recurring payment until the subscription expires"
        #             )

        logger.debug("get existing contract end")
        return order, contract

    def _process_modify_items(self, items, raw_order):
        if len(items) > 1:
            logger.error("Only a modify item is supported per order item")
            raise OrderingError("Only a modify item is supported per order item")

        item = items[0]
        if "product" not in item:
            logger.error("It is required to specify product information in modify order items")
            raise OrderingError("It is required to specify product information in modify order items")

        product = item["product"]

        if "id" not in product:
            logger.error("It is required to provide product id in modify order items")
            raise OrderingError("It is required to provide product id in modify order items")

        client = InventoryClient()
        order, contract = self._get_existing_contract(client, product["id"])

        # Atomically verify processed=True and set to False (prevents race conditions)
        if not order.claim_contract_for_modification(product["id"]):
            logger.error("Only activated products are modifiable")
            raise OrderingError("Only activated products are modifiable")

        # Refresh and rebuild contracts to reflect the atomic update
        order.refresh_from_db()
        order.contracts = order.get_contracts()
        contract = next(c for c in order.contracts if c.product_id == product["id"])
        logger.debug(f"contract product id: {contract.product_id}")

        order.order_id = raw_order["id"]
        order.save()

        mod_order = {**raw_order, "productOrderItem": items}

        # The modified item is treated as an initial payment
        charging_engine = ChargingEngine(order)
        return charging_engine.resolve_charging(type_="initial", related_contracts=[contract], raw_order=mod_order)

    def _process_delete_items(self, items):
        for item in items:
            if "product" not in item:
                logger.error("It is required to specify product information in delete order items")
                raise OrderingError("It is required to specify product information in delete order items")

            product = item["product"]

            if "id" not in product:
                logger.error("It is required to provide product id in delete order items")
                raise OrderingError("It is required to provide product id in delete order items")

            # Set the contract as terminated
            client = InventoryClient()
            order, contract = self._get_existing_contract(client, product["id"])

            if not order.claim_contract_for_termination(product["id"]):
                logger.error("Only activated products are deletable")
                raise OrderingError("Only activated products are deletable")

            # Terminate product in the inventory
            client.terminate_product(product["id"])

    @rollback()
    def process_order(self, customer, order, terms_accepted=False):
        """
        Process the different order items included in a given ordering depending on its action field
        :param customer:
        :param order:
        :return:
        """

        self._customer = customer

        # Classify order items by action
        items = {"add": [], "modify": [], "delete": [], "no_change": []}
        for item in order["productOrderItem"]:
            items[item["action"].lower()].append(item)

        total_len= len(order["productOrderItem"])

        if len(items["add"]) != total_len and len(items["modify"]) != total_len and len(items["delete"]) != total_len :
            logger.error("It is not possible to process mixed actions in the same order")
            raise OrderingError("It is not possible to process mixed actions in the same order")

        # Process order items separately depending on its action. no_change items are not processed
        if len(items["delete"]):
            self._process_delete_items(items["delete"])

        redirection_url = None
        if len(items["modify"]):
            redirection_url = self._process_modify_items(items["modify"], order)

        # Process add items
        if len(items["add"]):
            description = ""
            if "description" in order:
                description = order["description"]

            if "billingAccount" not in order:
                raise OrderingError("Missing billing account in product order")

            # Filter out the items that are not going to be processed
            process_items, offering_names = self._filter_add_items(items["add"])
            logger.info("Items are being processed")

            if len(process_items) == 0:
                # No contracts to process, all the items as manual.
                NotificationsHandler.send_provider_notification(order, offering_names)
                return None

            # Update status of items to be processed
            self.ordering_client.update_items_state(order, "inProgress", root_state="inProgress", items=[item["item"] for item in process_items])

            logger.info("Status of orders and items set to inProgress")

            redirection_url = self._process_add_items(process_items, order, description, terms_accepted)
            NotificationsHandler.send_provider_notification(order, offering_names)

        if len(items["modify"]):
            self.ordering_client.update_items_state(order, "inProgress", root_state="inProgress", items=items["modify"])
        if len(items["delete"]):
            deleteState = "completed" if len(items["delete"]) == len(order["productOrderItem"]) else "inProgress"
            self.ordering_client.update_items_state(order, "completed", root_state=deleteState, items=items["delete"])

        return redirection_url

    def get_offer_info(self, orderItem):

        offering_id = orderItem["productOffering"]["href"]

        offering_url = get_service_url("catalog", f"/productOffering/{offering_id}")
        offering_info = self._download(offering_url, "product offering", orderItem["id"])
        return offering_info

    def get_offer_info_by_item_id(self, item_id):

        offering_url = get_service_url("catalog", f"/productOffering/{item_id}")
        offering_info = self._download(offering_url, "v2: product offering", item_id)
        return offering_info

    def complete_inventory_product(self, order, orderItem, offering_info, extra_char=None, contract=None):
        resources = []
        services = []
        inventory_client = InventoryClient()

        # Check if automatical payment mode is enabled
        product = inventory_client.build_product_model(orderItem, order["id"], order["billingAccount"], order["orderDate"]) if contract == None\
            else inventory_client.get_product_for_patch(contract.product_id)

        # Instantiate services and resources if needed
        if "productSpecification" in offering_info and f"oid-{order['id']}" == product["name"]:

            spec_id = offering_info["productSpecification"]["id"]
            spec_url = get_service_url("catalog", f"/productSpecification/{spec_id}")

            spec_info = self._download(spec_url, "product specification", orderItem["id"])

            if "resourceSpecification" in spec_info:
                # Create resources in the inventory
                resources = [
                    inventory_client.create_resource(resource["id"], product.get("relatedParty", []))
                    for resource in spec_info["resourceSpecification"]
                ]

            if "serviceSpecification" in spec_info:
                # Create services in the inventory
                services = [
                    inventory_client.create_service(service["id"], product.get("relatedParty", []))
                    for service in spec_info["serviceSpecification"]
                ]

        if len(resources) > 0:
            product["realizingResource"] = [{"id": resource, "href": resource} for resource in resources]

        if len(services) > 0:
            product["realizingService"] = [{"id": service, "href": service} for service in services]

        # This cannot work until the Service Intentory API is published
        # product["productCharacteristic"].extend([{"name": "service", "value": service}] for service in services)

        # ready to overwrite product characteristic
        logger.debug("product characteristic treatment")

        if contract and contract.prd_after_paid:
            product["productCharacteristic"] = (extra_char or []) + contract.prd_after_paid["product_characteristic"]
            product["productPrice"] = contract.prd_after_paid["product_price"]
        elif extra_char:
            product.setdefault("productCharacteristic", []).extend(extra_char)

        logger.info("Creating/updating product in the inventory")
        new_product = inventory_client.create_product(product) if contract == None\
            else inventory_client.patch_product(contract.product_id, product)

        return new_product

    def notify_completed(self, order):
        #####
        ### TODO: We need to refactor this method to create the inventory items when the
        ### Product order is completed for other methods
        #####

        # Process product order items to instantiate the inventory
        # Get order from the database
        order_model: Order = Order.objects.get(order_id=order["id"])

        extra_char = []
        for sale_id in order_model.sales_ids:
            extra_char.append({"name": "paymentPreAuthorizationId", "value": sale_id})

        processed_items = []
        activated_products = []
        item_states = {
            "unchecked": 0,
            "acknowledged": 0,
            "cancelled": 0,
            "completed": 0,
            "inProgress": 0,
            "pending": 0,
            "failed": 0
        }

        logger.debug("Processing completed order items")
        for orderItem in order["productOrderItem"]:
            contracts = [ cnt for cnt in order_model.get_contracts() if cnt.item_id == orderItem["id"] ]
            # filter out manual modes and custom price type
            if len(contracts) == 0:
                item_states[orderItem.get("state", "unchecked")] += 1
                continue

            contract: Contract = contracts[0]

            # Get product offering
            offering_info = self.get_offer_info(orderItem)
            logger.debug("Read offering info")

            # filter out non-automatic procurements
            if "productOfferingTerm" in offering_info:
                mode = 'manual'
                for term in offering_info["productOfferingTerm"]:
                    if (term.get("name") or "").lower() == "procurement":
                        mode = (term.get("description") or "manual").lower()
                        break

                if mode != 'automatic':
                    item_states[orderItem.get("state", "unchecked")] += 1
                    continue

            logger.debug("Creating inventory product")
            new_product = self.complete_inventory_product(order, orderItem, offering_info, extra_char=extra_char, contract=contract)

            logger.info("updating cb")
            billing_client = BillingClient()
            # TODO: propagate currency unit through the contract; TBD if it is needed or not
            item_cb = contract.customer_bill
            if "id" in item_cb and not item_cb.get("internal", False):
                billing_client.set_customer_bill("settled", item_cb["id"])

            logger.info("customer bill updated")
            if self._get_mode(offering_info) == "automatic":
                on_product_activation(new_product, order, contract)

            self._activate_order_product(order, new_product)
            order_model.mark_contract_as_processed(contract.item_id)
            processed_items.append(orderItem)

            activated_products.append((new_product, offering_info))

        self.ordering_client.update_items_state(order, "completed", items=processed_items)
        item_states["completed"] += len(processed_items)

        if item_states["completed"] == len(order["productOrderItem"]):
            self.ordering_client.update_state(order, "completed")
        elif item_states["completed"] + item_states["cancelled"] + item_states["failed"] == len(order["productOrderItem"]):
            self.ordering_client.update_state(order, "partial")
        elif item_states["inProgress"] + item_states["completed"] + item_states["cancelled"] + item_states["failed"]  > 0:
            self.ordering_client.update_state(order, "inProgress")
        elif item_states["acknowledged"] > 0:
            self.ordering_client.update_state(order, "acknowledged")

        for product, offering in activated_products:
            NotificationsHandler.send_acquired_notification(product, offering)

        logger.info("Items completed")

    def _payment_characteristics(self, order_model: Order, contract: Contract):
        extra_char = []
        attr_name = "paymentPreAuthorizationId"
        if settings.PAYMENT_METHOD != "dpas":
            try:
                record = PaymentRecord.get_by_customer_bill_id(contract.customer_bill.get("id"))
                if record.payment_type == "stripe":
                    attr_name = "stripeCheckoutSessionId"
                elif record.payment_type == "redsys":
                    attr_name = "redsysPreAuthorizationId"
            except Exception:
                pass
        for sale_id in order_model.sales_ids:
            extra_char.append({"name": attr_name, "value": sale_id})
        return extra_char

    def activate_free_contracts(self, order_model: Order, raw_order: dict, free_item_ids: list) -> bool:
        success = True
        items_by_id = {item["id"]: item for item in raw_order["productOrderItem"]}
        for item_id in free_item_ids:
            try:
                item = items_by_id[item_id]
                if item.get("state") in ("completed", "failed", "cancelled"):
                    continue
                contract = order_model.get_item_contract(item_id)
                if contract.processed:
                    continue
                offering_info = self.get_offer_info(item)
                if self._get_mode(offering_info) == "automatic":
                    self._activate_automatic_item(order_model, contract, raw_order, offering_info, extra_char=[])
            except Exception:
                logger.exception("Could not activate free item %s of order %s", item_id, order_model.order_id)
                success = False
        return success

    def notify_item_completed(self, order_model: Order, contract: Contract, raw_order, bill_settled: bool = False):
        extra_char = self._payment_characteristics(order_model, contract)
        # Get product offering
        offering_info = self.get_offer_info_by_item_id(contract.item_id)

        # process only automatic procurement
        if "productOfferingTerm" in offering_info:
                mode = 'manual'
                for term in offering_info["productOfferingTerm"]:
                    if (term.get("name") or "").lower() == "procurement":
                        mode = (term.get("description") or "manual").lower()
                        break

                if mode != 'automatic':
                    if mode == "payment-automatic" and any(
                        item["id"] == contract.item_id and item.get("state") == "completed"
                        for item in raw_order["productOrderItem"]
                    ):  # We need to add preAuthId for semi items that the seller has already completed
                        if extra_char:
                            inventory = InventoryClient()
                            product = inventory.get_product(contract.product_id)
                            chars = product.get("productCharacteristic") or []
                            existing = {(char.get("name"), str(char.get("value"))) for char in chars}
                            additions = [
                                char for char in extra_char if (char["name"], str(char["value"])) not in existing
                            ]
                            if additions:
                                inventory.patch_product(contract.product_id, {"productCharacteristic": chars + additions})
                    order_model.mark_contract_as_processed(contract.item_id)
                    # Update the billing for automatic payment
                    if mode == "payment-automatic" and not bill_settled:
                        self._settle_semi_bill(contract)
                    return

        self._activate_automatic_item(order_model, contract, raw_order, offering_info, extra_char)

    def _activate_automatic_item(
        self, order_model: Order, contract: Contract, raw_order: dict, offering_info: dict, extra_char: list
    ):
        item_states = {
            "unchecked": 0,
            "acknowledged": 0,
            "cancelled": 0,
            "completed": 1,
            "inProgress": 0,
            "pending": 0,
            "failed": 0
        }
        logger.debug("Processing an individual order item")

        processed_items = []
        activated_products = []
        for orderItem in raw_order["productOrderItem"]:
            if contract.item_id == orderItem["id"]:
                new_product = self.complete_inventory_product(raw_order, orderItem, offering_info, extra_char=extra_char, contract=contract)
                logger.info("updating cb")
                billing_client = BillingClient()
                # TODO: propagate currency unit through the contract; TBD if it is needed or not
                item_cb = contract.customer_bill
                if "id" in item_cb and not item_cb.get("internal", False): # internal for cbs that are not stored in tmforum api (e.g usage/pospaid cbs)
                    billing_client.set_customer_bill("settled", item_cb["id"])

                logger.info("customer bill updated")
                if self._get_mode(offering_info) == "automatic":
                    on_product_activation(new_product, raw_order, contract)
                self._activate_order_product(raw_order, new_product)

                order_model.mark_contract_as_processed(contract.item_id)
                processed_items.append(orderItem)

                activated_products.append((new_product, offering_info))
            else:
                item_states[orderItem.get("state", "unchecked")] += 1

        root_state = None
        if item_states["completed"] == len(raw_order["productOrderItem"]):
            root_state = "completed"
        elif item_states["completed"] + item_states["cancelled"] + item_states["failed"] == len(raw_order["productOrderItem"]):
            root_state = "partial"
        elif item_states["inProgress"] + item_states["completed"] + item_states["cancelled"] + item_states["failed"]  > 0:
            root_state = "inProgress"
        elif item_states["acknowledged"] > 0:
            root_state = "acknowledged"
        else:
            raise OrderingError("error setting root state")

        self.ordering_client.update_items_state(raw_order, "completed", items=processed_items, root_state=root_state)

        for product, offering in activated_products:
            NotificationsHandler.send_acquired_notification(product, offering)

        logger.info("Item completed")

    def _get_order_model_by_bill(self, customer_bill_id):
        try:
            order_model = Order.get_by_customer_bill_id(customer_bill_id)
        except OrderingError:
            order_model = None

        return order_model

    def _get_order_model_by_product(self, customer_bill_id):
        # Scheduled recurring bills reference the product through their ACBRs.
        renewal_product_id = BillingClient().get_product_id_by_cb(customer_bill_id)
        if not renewal_product_id:
            return None, None

        try:
            order_model = Order.get_by_product_id(renewal_product_id)
        except OrderingError:
            logger.info("No local purchase for settled bill %s", customer_bill_id)
            return None, None

        return order_model, renewal_product_id

    def complete_cb_webhook(self, customer_bill_id):
        db = get_database_connection()
        order_model = self._get_order_model_by_bill(customer_bill_id)

        if order_model is None:
            # This is a recurring bill
            order_model, renewal_product_id = self._get_order_model_by_product(customer_bill_id)

            if order_model is None:
                return

            contract = order_model.get_product_contract(renewal_product_id)
            on_product_renewal(order_model, contract, customer_bill_id)

        else:
            try:
                pre_value = db.wstore_order.find_one_and_update({"_id": order_model.pk}, {"$set": {"_lock": True}})
                if not pre_value or "_lock" in pre_value and pre_value["_lock"]:
                    order_model = None
                    return {"locked": True}

                contract = order_model.get_contract_by_cb_id(customer_bill_id)
                if contract.processed:
                    return

                order = self.ordering_client.get_order(order_model.order_id)
                self.notify_item_completed(order_model, contract, order, bill_settled=True)
            finally:
                if order_model is not None:
                    db.wstore_order.find_one_and_update({"_id": order_model.pk}, {"$set": {"_lock": False}})

    def _settle_semi_bill(self, contract):
        logger.info("updating cb")
        # TODO: propagate currency unit through the contract; TBD if it is needed or not
        item_cb = contract.customer_bill
        if item_cb.get("id") and not item_cb.get("internal", False):
            try:
                BillingClient().set_customer_bill("settled", item_cb["id"])
            except RequestException:
                logger.exception("Payment confirmed but could not settle customer bill %s", item_cb["id"])

    def process_order_completed(self, raw_order_only_completed, products=()): # for manual procurement
        # TBD: It is easy to set a checking that only allows activation of product if it was paid previously
        orders = Order.objects.filter(order_id=raw_order_only_completed["id"])
        logger.debug('starting a non-automatic procurement handling')

        order_model = None
        if len(orders) > 0:
            order_model = orders[0]
        else:
            logger.info("Order not found in the database, externally processed or fully manual")

        def offering_id(item):
            ref = item.get("productOffering") or {}
            return ref.get("id") or ref.get("href")

        contracts_by_item_id = {c.item_id: c for c in order_model.get_contracts()} if order_model is not None else {}
        products_by_id = {p["id"]: p for p in products}
        products_by_offering_id = {offering_id(p): p for p in products if p.get("productOffering")}
        activated_products = []
        for orderItem in raw_order_only_completed["productOrderItem"]:  # The raw order is expected to be with only completed items
            contract = contracts_by_item_id.get(orderItem["id"])
            if contract is not None:
                product = products_by_id.get(contract.product_id)
            else:
                # Manual items have no contract linking them to an inventory product.
                product = products_by_offering_id.get(offering_id(orderItem))

            if product is not None and product.get("status") != "created":
                continue

            offering_info = self.get_offer_info(orderItem)
            if self._get_mode(offering_info) == "automatic":
                continue

            # Create the product for the orderItem
            if contract is not None:
                extra_char = self._payment_characteristics(order_model, contract) if contract.processed else []
                product = self.complete_inventory_product(
                    raw_order_only_completed, orderItem, offering_info, extra_char=extra_char, contract=contract
                )
                self._activate_order_product(raw_order_only_completed, product)
            else:
                # Activate product for manual payment
                if product is None:
                    product = self.complete_inventory_product(raw_order_only_completed, orderItem, offering_info)
                self._activate_order_product(raw_order_only_completed, product, manual=True)
            activated_products.append((product, offering_info))

        for product, offering in activated_products:
            NotificationsHandler.send_acquired_notification(product, offering)

    def _activate_order_product(self, order, product, manual=False):
        if manual:
            InventoryClient().activate_product(product["id"])
        else:
            result = self.activate_product(order["id"], product)
            if isinstance(result, tuple) and result[0] >= 400:
                raise OrderingError(result[1])


    def activate_product(self, order_id, product):
        # Get order
        order = Order.objects.get(order_id=order_id)
        billing_client = BillingClient()
        contract = None

        # Search contract
        for cont in order.get_contracts():
            if product["productOffering"]["id"] == cont.offering:
                contract = cont

        if contract is None:
            return 404, "There is not a contract for the specified product"

        # Change product state to active
        inventory_client = InventoryClient()
        activation_date = inventory_client.activate_product(product["id"])

        # TODO: Update acbr period
        # acbrs = billing_client.get_acbrs_by_cb(contract.product_id, contract.customer_bill)
        # new_acbr_period = ...
        # billing_client.set_acbrs_new_period...
