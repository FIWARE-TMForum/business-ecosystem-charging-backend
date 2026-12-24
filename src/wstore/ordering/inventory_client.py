# -*- coding: utf-8 -*-

# Copyright (c) 2016 CoNWeT Lab., Universidad Politécnica de Madrid
# Copyright (c) 2023 Future Internet Consulting and Development Solutions S.L.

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


import logging
import requests
from requests.exceptions import HTTPError
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4
from urllib.parse import urljoin, urlparse

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from wstore.store_commons.utils.url import get_service_url
from wstore.store_commons.utils.party import get_operator_party_roles, normalize_party_ref
from wstore.charging_engine.utils import to_utc_z
from wstore.ordering.models import PendingTermination
from wstore.ordering.errors import InventoryError

logger = logging.getLogger(__name__)


class InventoryClient:
    def __init__(self):
        pass

    def _build_callback_url(self):
        # Use the local site for registering the callback
        site = settings.LOCAL_SITE

        return urljoin(site, "charging/api/orderManagement/products")

    def get_hubs(self):
        url = get_service_url("inventory", "/hub")

        r = requests.get(url)
        r.raise_for_status()
        return r.json()

    def create_inventory_subscription(self):
        """
        Creates a subscription to the inventory API so the server will be able to activate products
        """

        callback_url = self._build_callback_url()

        for hub in self.get_hubs():
            if hub["callback"] == callback_url:
                break
        else:
            callback = {"callback": callback_url}

            url = get_service_url("inventory", "/hub")
            r = requests.post(url, json=callback)

            if r.status_code != 201 and r.status_code != 409:
                msg = "It hasn't been possible to create inventory subscription, "
                msg += "please check that the inventory API is correctly configured "
                msg += "and that the inventory API is up and running"
                raise ImproperlyConfigured(msg)

    def get_product(self, product_id):
        url = get_service_url("inventory", "/product/" + str(product_id))

        r = requests.get(url)
        r.raise_for_status()

        return r.json()

    def _get_inventory_instance(self, kind, instance_id):
        url = get_service_url(kind + "_inventory", "/" + kind + "/" + str(instance_id))
        response = requests.get(url, verify=settings.VERIFY_REQUESTS, timeout=30)
        response.raise_for_status()
        return response.json()

    def get_service(self, service_id):
        """Retrieve a purchased service from service inventory."""
        return self._get_inventory_instance("service", service_id)

    def get_resource(self, resource_id):
        """Retrieve a purchased resource from resource inventory."""
        return self._get_inventory_instance("resource", resource_id)

    def get_product_for_patch(self, product_id):
        """
        Retrieves a product and removes read-only fields that should not be included in PATCH requests
        :param product_id: Id of the product to retrieve
        :return: Product object without read-only fields
        """
        product = self.get_product(product_id)

        # Remove read-only fields that should not be sent in PATCH requests
        product.pop('id', None)
        product.pop('href', None)

        return product

    def get_products(self, query={}):
        """
        Retrieves a set of products that can be filtered providing a query dict
        :param query: Dict containing the query used to filter the products
        :return: List of resulting products
        """

        qs = "?"
        for k, v in query.items():
            qs += "{}={}&".format(k, v)

        url = get_service_url("inventory", "/product" + qs[:-1])

        r = requests.get(url)
        r.raise_for_status()

        return r.json()

    def _iter_inventory(self, api, path, query, fallback_fields=None):
        offset = 0
        page_size = 100
        query = dict(query or {})
        fallback_fields = fallback_fields or {}

        while True:
            params = {**query, "offset": offset, "limit": page_size}
            response = requests.get(
                get_service_url(api, path), params=params, verify=settings.VERIFY_REQUESTS, timeout=30
            )
            try:
                response.raise_for_status()
            except HTTPError:
                if (
                    any(key in query for key in fallback_fields)
                    and response.status_code in (400, 500)
                ):
                    query = {fallback_fields.get(key, key): value for key, value in query.items()}
                    fallback_fields = {}
                    logger.warning("%s rejected query fields; retrying with fallback fields", api)
                    continue
                raise
            entries = response.json()

            if not isinstance(entries, list):
                raise InventoryError("The inventory returned an invalid collection")

            yield from entries

            if len(entries) < page_size:
                return

            offset += len(entries)

    def iter_services(self, query=None):
        # FIWARE TMForum 1.10.2 requires its internal field name for filtering.
        return self._iter_inventory(
            "service_inventory", "/service", query,
            fallback_fields={"serviceCharacteristic.value": "serviceCharacteristic.tmfValue"},
        )

    def iter_resources(self, query=None):
        return self._iter_inventory(
            "resource_inventory", "/resource", query,
            fallback_fields={"resourceCharacteristic.value": "resourceCharacteristic.tmfValue"},
        )

    def iter_products(self, query=None):
        return self._iter_inventory("inventory", "/product", query)

    def patch_product(self, product_id, patch_body):
        """
        Patch a given product according to the provided patch values
        :param product_id: Id if the product to be patched
        :param patch_body: New values for the product fields to be patched
        """
        # Build product url
        url = get_service_url("inventory", "/product/" + str(product_id))

        try:
            response = requests.patch(url, json=patch_body)
            response.raise_for_status()
        except requests.exceptions.HTTPError as e:
            raise

        return response.json()

    def activate_product(self, product_id):
        """
        Activates a given product by changing its state to Active and providing a startDate
        :param product_id: Id of the product to be activated
        :return activation datetime
        """
        activation_date = to_utc_z(datetime.now(timezone.utc))
        patch_body = {
            "status": "active",
            "startDate": activation_date
        }
        self.patch_product(product_id, patch_body)
        return activation_date

    def suspend_product(self, product_id):
        """
        Suspends a given product by changing its state to Suspended
        :param product_id: Id of the product to be suspended
        """
        patch_body = {"status": "suspended"}
        self.patch_product(product_id, patch_body)

    def terminate_product(self, product_id):
        """
        terminates a given product by changing its state to Terminated
        :param product_id: Id of the product to be terminated
        """

        # Activate the product since it must be in active state to be terminated
        # try:
        #     self.activate_product(product_id)
        # except:
        #     pass

        product = self.get_product(product_id)

        resource_ids = [r["id"] for r in product.get("realizingResource", [])]
        service_ids = [s["id"] for s in product.get("realizingService", [])]

        pending = PendingTermination(
            product_id=product_id,
            realizing_resources=resource_ids,
            realizing_services=service_ids,
            created_at=datetime.utcnow(),
        )
        pending.save()

        try:
            self._do_terminate(product_id, resource_ids, service_ids)
        except Exception:
            logger.exception("terminate_product failed for product %s; PendingTermination kept for recovery", product_id)
            raise

        pending.delete()

    def _do_terminate(self, product_id, resource_ids, service_ids):
        # Import here because plugin dispatch also uses InventoryClient.
        from wstore.asset_manager.resource_plugins.decorators import on_product_termination
        from wstore.ordering.models import Order

        try:
            order = Order.get_by_product_id(product_id)
            on_product_termination(order, order.get_product_contract(product_id))
        except Exception:
            logger.exception("Plugin termination notification failed for product %s", product_id)

        # Keep track of the resources/services already patched so they can be
        # rolled back if a later patch fails
        patched_resources = []
        patched_services = []

        try:
            for resource_id in resource_ids:
                resource_url = get_service_url("resource_inventory", "/resource/" + str(resource_id))
                response = requests.patch(resource_url, json={"resourceStatus": "suspended"}, verify=settings.VERIFY_REQUESTS)
                response.raise_for_status()
                patched_resources.append(resource_id)

            for service_id in service_ids:
                service_url = get_service_url("service_inventory", "/service/" + str(service_id))
                response = requests.patch(service_url, json={"state": "terminated"}, verify=settings.VERIFY_REQUESTS)
                response.raise_for_status()
                patched_services.append(service_id)

            patch_body = {
                "status": "terminated",
                "terminationDate": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }
            self.patch_product(product_id, patch_body)
        except Exception as e:
            # Roll back every resource/service already moved to its termination state
            for resource_id in patched_resources:
                resource_url = get_service_url("resource_inventory", "/resource/" + str(resource_id))
                requests.patch(resource_url, json={"resourceStatus": "reserved"}, verify=settings.VERIFY_REQUESTS)

            for service_id in patched_services:
                service_url = get_service_url("service_inventory", "/service/" + str(service_id))
                requests.patch(service_url, json={"state": "reserved"}, verify=settings.VERIFY_REQUESTS)

            raise InventoryError(f"TMF api error - {e}")

    def create_product(self, product):
        url = get_service_url("inventory", "/product")

        response = requests.post(url, json=product)
        response.raise_for_status()

        return response.json()

    ####
    def download_spec(self, catalog_endpoint, spec_path, spec_id):
        spec_url = get_service_url(catalog_endpoint, f"{spec_path}/{spec_id}")
        resp = requests.get(spec_url, verify=settings.VERIFY_REQUESTS)
        return resp.json()

    def build_inventory_char(self, spec_char, value_field):
        value = None
        values = spec_char.get(value_field) or []
        for val in values:
            if len(values) == 1 or val.get("isDefault", False):
                if "valueFrom" in val:
                    value = str(val["valueFrom"]) + " - " + str(val.get("valueTo"))
                else:
                    value = str(val.get("value"))

                if val.get("unitOfMeasure"):
                    value += " " + val["unitOfMeasure"]

        return {
            "id": "urn:ngsi-ld:characteristic:{}".format(str(uuid4())),
            "name": spec_char.get("name"),
            "valueType": "string",
            "value": value
        }

    def create_resource(self, resource_id, rel_parties):
        # Get resource specification        
        resource_spec = self.download_spec("resource_catalog", '/resourceSpecification', resource_id)

        parties = [normalize_party_ref(party) for party in rel_parties]

        resource = {
            "resourceSpecification": {
                "id": str(resource_id),
                "href": resource_spec.get("href") or str(resource_id),
            },
            "resourceCharacteristic": [self.build_inventory_char(char, "resourceSpecCharacteristicValue") for char in resource_spec.get("resourceSpecCharacteristic") or []],
            "relatedParty": parties,
            "resourceStatus": "reserved",
            "startOperatingDate": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        }

        if "name" in resource_spec:
            resource["name"] = resource_spec["name"]
            resource["resourceSpecification"]["name"] = resource_spec["name"]

        if "description" in resource_spec:
            resource["description"] = resource_spec["description"]

        resource_url = get_service_url("resource_inventory", "/resource")

        inv_response = requests.post(resource_url, json=resource, verify=settings.VERIFY_REQUESTS)
        inv_response.raise_for_status()
        inv_resource = inv_response.json()

        return inv_resource["id"]

    def create_service(self, service_id, rel_parties):
        # Get service specification
        service_spec = self.download_spec("service_catalog", '/serviceSpecification', service_id)

        parties = [normalize_party_ref(party) for party in rel_parties]

        service = {
            "serviceSpecification": {
                "id": str(service_id),
                "href": service_spec.get("href") or str(service_id),
            },
            "serviceCharacteristic": [self.build_inventory_char(char, "characteristicValueSpecification") for char in service_spec.get("specCharacteristic") or []],
            "relatedParty": parties,
            "state": "reserved",
            "startDate": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        }
        if "name" in service_spec:
            service["name"] = service_spec["name"]
            service["serviceSpecification"]["name"] = service_spec["name"]

        if "description" in service_spec:
            service["description"] = service_spec["description"]

        resource_url = get_service_url("service_inventory", "/service")
        inv_response = requests.post(resource_url, json=service, verify=settings.VERIFY_REQUESTS)
        inv_response.raise_for_status()
        inv_service = inv_response.json()
        return inv_service["id"]

    def get_product_price(self, price):
        # Build a price object compatible with 
        return {
            "productOfferingPrice": {
                "id": price["id"],
                "href": price["id"]
            }
        }

    def get_price_component(self, price_id):
        price_url = get_service_url("catalog", "/productOfferingPrice/{}".format(price_id))

        resp = requests.get(price_url, verify=settings.VERIFY_REQUESTS)
        price = resp.json()

        return price

    def get_list_of_prices(self, price_model):
        price = self.get_price_component(price_model["id"])
        result = [self.get_product_price(price)]

        if "isBundle" in price and price["isBundle"]:
            result.extend([
                self.get_product_price(self.get_price_component(bundle["id"]))
            for bundle in price.get("bundledPopRelationship", [])])

        return result

    def build_product_model(self, order_item, order_id, billing_account, order_date):
        product = deepcopy(order_item["product"])

        product["orderDate"] = order_date
        product["name"] = "oid-{}".format(order_id)
        product["status"] = "created"
        product["productOffering"] = order_item["productOffering"]

        if "productCharacteristic" not in product:
                product["productCharacteristic"] = []

        if "itemTotalPrice" in order_item and len(order_item["itemTotalPrice"]) > 0:
            product["productPrice"] = self.get_list_of_prices(order_item["itemTotalPrice"][0]["productOfferingPrice"])

        product["billingAccount"] = billing_account

        # Add the referred type
        product["relatedParty"] = [
            normalize_party_ref({
                "id": party["id"],
                "href": party.get("href", party["id"]),
                "role": party.get("role")
            }) for party in product.get("relatedParty") or []
        ]

        product["relatedParty"].extend(get_operator_party_roles())

        return product
