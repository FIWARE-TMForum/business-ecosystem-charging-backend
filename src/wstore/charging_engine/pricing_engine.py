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

from logging import getLogger
from os import environ
import requests
from decimal import ROUND_HALF_UP, Decimal
from datetime import datetime
from zeep import Client, Settings

from django.conf import settings

from wstore.store_commons.utils.url import get_service_url

ENDPOINT_URL = environ.get("BAE_CB_VAT_URL", "https://ec.europa.eu/taxation_customs/tedb/ws/").rstrip("/") + "/"
WSDL_URL = ENDPOINT_URL + "VatRetrievalService.wsdl"
logger = getLogger("wstore.default_logger")

class PriceEngine:
    # Period constants
    PERIOD_ONETIME = "onetime"
    PERIOD_MONTH = "1 month"
    def download_pricing(self, pop_id):
        price_url = get_service_url("catalog", "/productOfferingPrice/{}".format(pop_id))
        request = requests.get(price_url, verify=settings.VERIFY_REQUESTS)
        pricing = request.json()
        return pricing

    def _process_usage_value(self, component, usage):
        total = Decimal("0")
        for usage_item in usage:
            if (
                "usageSpecification" in usage_item
                and "id" in usage_item["usageSpecification"]
                and "usageSpecId" in component
                and usage_item["usageSpecification"]["id"] == component["usageSpecId"]
            ):
                units = (component.get("unitOfMeasure") or {}).get("units")
                for usage_char in usage_item.get("usageCharacteristic") or []:
                    if units is not None and usage_char.get("name") == units:
                        total += Decimal(str(usage_char["value"])) * Decimal(str(component["price"]["value"]))

        return total

    def _process_price_component(self, component, prd_selected_chars, aggregated, usage):
        # Check if the component needs to be applied
        tail_value = None
        if "prodSpecCharValueUse" in component:
            conditions = {}
            logger.debug(f"prodSpecCharValueUse:{component['prodSpecCharValueUse']}")

            for val in component["prodSpecCharValueUse"]:
                value = None
                # CHECK
                if "productSpecCharacteristicValue" in val and len(val["productSpecCharacteristicValue"]) > 0:
                    if val["productSpecCharacteristicValue"][0].get("value") != None:
                        logger.debug("normal")
                        value = {
                            "name": "normal", 
                            "value": val["productSpecCharacteristicValue"][0]["value"]}
                    elif val["productSpecCharacteristicValue"][0].get("valueFrom") != None and val["productSpecCharacteristicValue"][0].get("valueTo") !=None:
                        logger.debug("tailored")
                        value = {
                            "name": "tailored",
                            "valueFrom": val["productSpecCharacteristicValue"][0]["valueFrom"],
                            "valueTo": val["productSpecCharacteristicValue"][0]["valueTo"]
                            }

                conditions[val["name"].lower()] = value

            if value == None: # invalid price component, every price component should have value or (valueFrom, valueTo)
                return

            found = 0
            for spec_char in prd_selected_chars:
                if spec_char["name"].lower() in conditions:
                    condition = conditions[spec_char["name"].lower()]
                    if condition["name"] == "tailored" and spec_char["value"] >= condition["valueFrom"] and spec_char["value"] <= condition["valueTo"]: # integer numbers
                        logger.debug("found tailored")
                        found += 1
                        tail_value = Decimal(str(spec_char["value"]))
                        continue

                    if condition["name"] == "normal" and str(condition["value"]) == str(spec_char["value"]):
                        logger.debug("found tailored")
                        found += 1

            if len(conditions) != found:
                # The component is not processed
                return

        if component["priceType"] not in aggregated:
            aggregated[component["priceType"]] = {}

        period_key = self.PERIOD_ONETIME
        if "recurringChargePeriodType" in component and "recurringChargePeriodLength" in component:
            period_key = "{} {}".format(
                component["recurringChargePeriodLength"], component["recurringChargePeriodType"]
            )

        if component["priceType"].lower() == "usage":
            period_key = self.PERIOD_MONTH

        if period_key not in aggregated[component["priceType"]]:
            aggregated[component["priceType"]][period_key] = {"value": Decimal("0")}

        component_value = Decimal(str(component["price"]["value"]))
        if component["priceType"] == "usage" and len(usage) > 0:
            component_value = self._process_usage_value(component, usage)

        if tail_value is None:
            aggregated[component["priceType"]][period_key]["value"] += component_value
        else:
            tailored_price = component_value * tail_value
            aggregated[component["priceType"]][period_key]["value"] += tailored_price

    def _proccess_price_component_indv(self, price_component, prd_selected_chars, indv: list, usage):
        tail_value = None
        if "prodSpecCharValueUse" in price_component:
            conditions = {}
            logger.debug(f"prodSpecCharValueUse:{price_component['prodSpecCharValueUse']}")

            for val in price_component["prodSpecCharValueUse"]:
                value = None
                # CHECK
                if "productSpecCharacteristicValue" in val and len(val["productSpecCharacteristicValue"]) > 0:
                    if val["productSpecCharacteristicValue"][0].get("value") != None:
                        logger.debug("normal")
                        value = {
                            "name": "normal",
                            "value": val["productSpecCharacteristicValue"][0]["value"]}
                    elif val["productSpecCharacteristicValue"][0].get("valueFrom") != None and val["productSpecCharacteristicValue"][0].get("valueTo") !=None:
                        logger.debug("tailored")
                        value = {
                            "name": "tailored",
                            "valueFrom": val["productSpecCharacteristicValue"][0]["valueFrom"],
                            "valueTo": val["productSpecCharacteristicValue"][0]["valueTo"]
                            }

                conditions[val["name"].lower()] = value

            if value == None: # invalid price component, every price component should have value or (valueFrom, valueTo)
                return

            found = 0
            for prd_selected_char in prd_selected_chars:
                if prd_selected_char["name"].lower() in conditions:
                    condition = conditions[prd_selected_char["name"].lower()]
                    if condition["name"] == "tailored" and prd_selected_char["value"] >= condition["valueFrom"] and prd_selected_char["value"] <= condition["valueTo"]: # integer numbers
                        logger.debug("found tailored")
                        found += 1
                        tail_value = Decimal(str(prd_selected_char["value"]))
                        continue

                    if condition["name"] == "normal" and str(condition["value"]) == str(prd_selected_char["value"]):
                        logger.debug("found normal")
                        found += 1

            if len(conditions) != found:
                # The component is not processed
                return

        # keys: price, period and priceType
        indv_price = {}

        period_key = self.PERIOD_ONETIME
        if "recurringChargePeriodType" in price_component and "recurringChargePeriodLength" in price_component:
            period_key = "{} {}".format(
                price_component["recurringChargePeriodLength"], price_component["recurringChargePeriodType"]
            )

        if price_component["priceType"].lower() == "usage":
            period_key = self.PERIOD_MONTH

        indv_price["priceType"] = price_component["priceType"]
        indv_price["period"] = period_key

        component_value = Decimal(str(price_component["price"]["value"]))
        if price_component["priceType"] == "usage":
            component_value = self._process_usage_value(price_component, usage)

        if tail_value is None:
            indv_price["price"] = component_value
        else:
            tailored_price = component_value * tail_value
            indv_price["price"] = tailored_price
        indv_price["id"] = price_component.get("id")
        indv_price["description"] = price_component["description"] if "description" in price_component else "empty description"
        indv_price["name"] = price_component["name"] if "name" in price_component else "empty name"
        indv.append(indv_price)

    def _get_party_char(self, party_id):
        # Check if the party is an individual or an organization
        user_type = party_id.rsplit(sep=":")[2]
        # Even though party_id is provided by the proxy, we validate it here to save an API call in case of invalid
        if user_type != "individual" and user_type != "organization":
            raise ValueError(f"Invalid user type: {user_type}")
        try:
            party_url = get_service_url("party", f"/{user_type}/{party_id}")
            response = requests.get(party_url)
            response.raise_for_status()
            result = response.json()
            return result["partyCharacteristic"],  user_type
        except Exception as e:
            logger.error(f"Error in process_price_component: {type(e).__name__}: {str(e)}")
            raise ValueError("Error fetching party information")

    def _get_customer_seller(self, related_party):
        customer_country = None
        seller_country = None
        customer_type = None
        seller_type = None
        customer_id = None
        seller_id = None

        for party_ref in related_party:
            party_id = party_ref["id"]
            party_chars, user_type = self._get_party_char(party_id)
            country = None

            for char in party_chars:
                if char["name"].lower() == "country" and "value" in char:
                    country = char["value"]

            if "role" in party_ref and party_ref["role"].lower() == settings.CUSTOMER_ROLE.lower():
                customer_country = country
                customer_type = user_type
                customer_id = party_id

            elif "role" in party_ref and party_ref["role"].lower() == settings.PROVIDER_ROLE.lower():
                seller_country = country
                seller_type = user_type
                seller_id = party_id
            # else cannot find the role

        return {"country": customer_country, "type": customer_type, "id": customer_id
                }, {"country":seller_country, "type": seller_type, "id": seller_id}

    def _search_ue_taxes(self, related_party, customer_country, seller_country):
        # Only between org taxes
        if (
            customer_country is None
            or seller_country is None
            or (customer_country is not None and seller_country is not None and customer_country != seller_country)
        ):
            return 0
        date_now = datetime.now().date().isoformat()
        customer_country = (
            customer_country if customer_country.lower() != "gr" else "EL"
        )  # Greece in fiscal contexts uses EL as country code
        args = {"memberStates": {"isoCode": customer_country}, "situationOn": date_now}

        try:
            client = Client(wsdl=WSDL_URL, settings=Settings())

            # Change endpoint manually (if the WSDL points to HTTP instead of HTTPS)
            client.service._binding_options["address"] = ENDPOINT_URL
        except Exception as e:
            logger.error(f"Failed to load WSDL from EU service: {e}")
            raise

        # Send the request
        try:
            response = client.service.retrieveVatRates(**args)
            results = response.vatRateResults
            standard = list(filter(lambda item: "type" in item and item["type"].lower() == "standard", results))
            if len(standard) == 1:
                return standard[0]["rate"]["value"]
            else:
                for vat in standard:
                    if vat["comment"] is None:
                        return vat["rate"]["value"]
            raise ValueError("Standard VAT rate unavailable for the selected country.")
        except ValueError as e:
            logger.error("Error calling the service: %s", str(e))
            raise

    # def _get_dft_bill_acc(self, party_id):
    #     try:
    #         billing_acc_url = get_service_url("account", f"/billingAccount?relatedParty.id={party_id}")
    #         response = requests.get(billing_acc_url)
    #         response.raise_for_status()
    #         result = response.json()
    #         for bill_acc in result:
    #             # Find default bill acc
    #             if "contact" in bill_acc and "contactMedium" in bill_acc["contact"][0]:
    #                 for medium in bill_acc["contact"][0]["contactMedium"]:
    #                     if "preferred" in medium and "mediumType" in medium and medium["preferred"] and medium["mediumType"] == "PostalAddress":
    #                         return medium["characteristic"]["country"]
    #         return None
    #     except:
    #         raise ValueError("Error searching for preferred biling address")


    def _calculate_taxes(self, related_party, selected_bill_acc=None):
        customer, seller = self._get_customer_seller(related_party)

        customer_country: str | None = customer["country"]
        customer_type: str = customer["type"]
        customer_id: str = customer["id"]
        seller_country: str | None = seller["country"]

        if customer_type == "individual":

            if selected_bill_acc and "contact" in selected_bill_acc and "contactMedium" in selected_bill_acc["contact"][0]:
                for medium in selected_bill_acc["contact"][0]["contactMedium"]:
                    if medium["mediumType"] == "PostalAddress":
                        customer_country = medium["characteristic"]["country"]
           # else, country is None bc individuals don't have partyChar with country attribute inside 
            return self._search_ue_taxes(related_party, customer_country, customer_country)

        else: # customer_type is an organization, checked in a previuos method
            return self._search_ue_taxes(related_party, customer_country, seller_country)

    def calculate_prices(self, data: dict, usage=[], preview=True, pop_components=None):
        aggregated = {}
        indv = []
        logger.debug("calculate prices")

        item = data["productOrderItem"][0]
        # 1) Download the POP
        if "itemTotalPrice" not in item or len(item["itemTotalPrice"]) == 0:
            # The item has no price, it is free
            return []

        if pop_components is not None:
            to_process = pop_components
        else:
            pop_id = item["itemTotalPrice"][0]["productOfferingPrice"]["id"] # always 1 (price plan)
            pricing = self.download_pricing(pop_id)

            # If the price is a bundle download the components
            if pricing.get("isBundle"):
                to_process = [self.download_pricing(pop["id"]) for pop in pricing.get("bundledPopRelationship", [])]
            else:
                to_process = [pricing]

        prd_selected_chars = []
        if "product" in item and "productCharacteristic" in item["product"]:
            prd_selected_chars = item["product"]["productCharacteristic"]

        for price_component in to_process:
            if preview is True:
                self._process_price_component(price_component, prd_selected_chars, aggregated, usage)
            else:
                self._proccess_price_component_indv(price_component, prd_selected_chars, indv, usage)

        # If the POP is not a bundle check the pricing
        # If the bundle is a pop download the models

        # If a characteristic has been defined check if the component have to be applied
        # If the charactristic is tailored apply the value
        logger.debug(f"aggregation: {aggregated}")

        result = []
        parties = None
        if "relatedParty" in data:
            parties = data["relatedParty"]
        else:
            parties = item["product"]["relatedParty"]
        tax = Decimal(
            repr(self._calculate_taxes(parties, data.get("billingAccount",{}).get("resolved", None)))
        )  # Needs to repr() first because Decimal(20.1) returns 20.10000000000000142108547152020037174224853515625
        if preview is True:
            for priceType in aggregated.keys():
                for period in aggregated[priceType].keys():
                    result.append(
                        self._build_price_result(priceType, period, Decimal(aggregated[priceType][period]["value"]), tax)
                    )
        else:
            for calculated_price_comp in indv:
                result.append(self._build_price_result(calculated_price_comp["priceType"], calculated_price_comp["period"], Decimal(calculated_price_comp["price"]), tax,
                                                       name=calculated_price_comp["name"], description=calculated_price_comp.get("description"), price_id=calculated_price_comp["id"]))
        return result

    def _build_price_result(self, price_type, period, duty_free: Decimal, tax_rate: Decimal, name = None, description = None, price_id = None):
      return {
          **({"name": name} if name else {}),
          **({"description": description} if description else {}),
          **({"priceId": price_id} if price_id else {}),
          "priceType": price_type,
          "recurringChargePeriod": period,
          "price": {
              "taxRate": str(tax_rate),
              "dutyFreeAmount": {"unit": "EUR", "value": str(duty_free)},
              "taxIncludedAmount": {
                  "unit": "EUR",
                  "value": str(
                      (duty_free + (duty_free * tax_rate / Decimal(100))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                  ),
              },
          },
          "priceAlteration": [],
      }
