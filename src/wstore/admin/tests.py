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
import smtplib
import ssl

from mock import MagicMock, patch
from parameterized import parameterized
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings

from wstore.admin import views
from wstore.admin.users import email_config


class AdminViewTestCase(TestCase):
    tags = ("notifications",)

    def setUp(self):
        views.requests = MagicMock()
        views.build_response = MagicMock()
        views.JsonResponse = MagicMock()
        views.EmailConfig = MagicMock()
        self._config_patcher = patch.object(views, "get_email_config")
        self._get_email_config = self._config_patcher.start()
        self.addCleanup(self._config_patcher.stop)
        self._get_email_config.side_effect = lambda: views.EmailConfig.objects.first()
        self._old_notification_recipient_email = settings.NOTIFICATION_RECIPIENT_EMAIL
        settings.NOTIFICATION_RECIPIENT_EMAIL = None

        self._email_instance = MagicMock()
        views.NotificationsHandler = MagicMock()
        views.NotificationsHandler.return_value = self._email_instance

    def tearDown(self):
        settings.NOTIFICATION_RECIPIENT_EMAIL = self._old_notification_recipient_email

    def _mock_request(self, body, method="POST", is_staff=False):
        request = MagicMock()
        request.method = method
        request.user.is_anonymous = False
        request.user.is_staff = is_staff
        request.META = {"CONTENT_TYPE": "application/json"}
        request.body = json.dumps(body)
        request.path = "/charging/api/orderManagement/notify/configured"
        return request

    def _contact_us_destinations(self, **overrides):
        destinations = {
            "general": "general@example.org",
            "technical": "technical@example.org",
            "onboarding": "onboarding@example.org",
            "legal": "legal@example.org",
            "compliance": "compliance@example.org",
        }
        destinations.update(overrides)
        return destinations

    def test_notifications_api(self):
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "sender": "",
            "recipient": "party_id"
        })

        response = MagicMock()
        response.json.return_value = {
            "contactMedium": [{
                "mediumType": "email",
                "characteristic": {
                    "emailAddress": "user@email.com"
                }
            }]
        }

        views.requests.get.return_value = response
        api = views.NotificationCollection(permitted_methods=("POST",))
        api.create(request)

        self._email_instance.send_custom_email.assert_called_once_with(
            "user@email.com", "Test subject", "Test message"
        )
        views.build_response.assert_called_once_with(request, 200, "Notification sent successfully")


    def test_notifications_api_invalid_body(self):
        request = self._mock_request({})

        api = views.NotificationCollection(permitted_methods=("POST",))
        api.create(request)

        views.build_response.assert_called_once_with(request, 400, "The provided data is not a valid JSON object")

    def test_notifications_api_party_not_found(self):
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "sender": "",
            "recipient": "party_id"
        })

        response = MagicMock()
        response.raise_for_status.side_effect = ValueError("Party not found")

        views.requests.get.return_value = response

        api = views.NotificationCollection(permitted_methods=("POST",))
        api.create(request)

        views.build_response.assert_called_once_with(request, 400, "Error fetching party information")

    def test_notifications_api_party_no_email(self):
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "sender": "",
            "recipient": "party_id"
        })

        response = MagicMock()
        response.json.return_value = {}

        views.requests.get.return_value = response
        api = views.NotificationCollection(permitted_methods=("POST",))
        api.create(request)

        views.build_response.assert_called_once_with(request, 400, "The recipient does not have a valid email address")

    def test_notifications_api_party_email_error(self):
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "recipient": "party_id"
        })

        response = MagicMock()
        response.json.return_value = {
            "contactMedium": [{
                "mediumType": "email",
                "characteristic": {
                    "emailAddress": "user@email.com"
                }
            }]
        }

        views.requests.get.return_value = response

        self._email_instance.send_custom_email.side_effect = Exception("Email service error")

        api = views.NotificationCollection(permitted_methods=("POST",))
        api.create(request)

        self._email_instance.send_custom_email.assert_called_once_with(
            "user@email.com", "Test subject", "Test message"
        )
        views.build_response.assert_called_once_with(request, 500, "Error sending notification email")

    def test_configured_notifications_api(self):
        email_config = MagicMock()
        email_config.contact_us_general = "general@example.org"
        email_config.contact_us_technical = "technical@example.org"
        email_config.contact_us_onboarding = "onboarding@example.org"
        email_config.contact_us_legal = "legal@example.org"
        views.EmailConfig.objects.first.return_value = email_config
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "supportType": "technical",
        })

        api = views.ConfiguredNotificationCollection(permitted_methods=("POST",))
        api.create(request)

        self._email_instance.send_custom_email.assert_called_once_with(
            "technical@example.org", "Test subject", "Test message"
        )
        views.build_response.assert_called_once_with(request, 200, "Notification sent successfully")

    def test_configured_notifications_api_invalid_body(self):
        request = self._mock_request({})

        api = views.ConfiguredNotificationCollection(permitted_methods=("POST",))
        api.create(request)

        views.build_response.assert_called_once_with(request, 400, "The provided data is not a valid JSON object")

    def test_configured_notifications_api_missing_recipient(self):
        email_config = MagicMock()
        email_config.contact_us_general = ""
        email_config.contact_us_technical = "technical@example.org"
        email_config.contact_us_onboarding = "onboarding@example.org"
        email_config.contact_us_legal = "legal@example.org"
        views.EmailConfig.objects.first.return_value = email_config
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "supportType": "general",
        })

        api = views.ConfiguredNotificationCollection(permitted_methods=("POST",))
        api.create(request)

        self._email_instance.send_custom_email.assert_not_called()
        views.build_response.assert_called_once_with(request, 500, "Configured notification recipient email is not set")

    def test_configured_notifications_api_email_error(self):
        email_config = MagicMock()
        email_config.contact_us_general = "general@example.org"
        email_config.contact_us_technical = "technical@example.org"
        email_config.contact_us_onboarding = "onboarding@example.org"
        email_config.contact_us_legal = "legal@example.org"
        views.EmailConfig.objects.first.return_value = email_config
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "supportType": "legal",
        })

        self._email_instance.send_custom_email.side_effect = Exception("Email service error")

        api = views.ConfiguredNotificationCollection(permitted_methods=("POST",))
        api.create(request)

        self._email_instance.send_custom_email.assert_called_once_with(
            "legal@example.org", "Test subject", "Test message"
        )
        views.build_response.assert_called_once_with(request, 500, "Error sending notification email")

    def test_configured_notifications_api_invalid_support_type(self):
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "supportType": "sales",
        })

        api = views.ConfiguredNotificationCollection(permitted_methods=("POST",))
        api.create(request)

        self._email_instance.send_custom_email.assert_not_called()
        views.build_response.assert_called_once_with(request, 400, "The provided data is not a valid JSON object")

    def test_configured_notifications_api_rejects_compliance_support_type(self):
        email_config = MagicMock()
        email_config.contact_us_compliance = "compliance@example.org"
        views.EmailConfig.objects.first.return_value = email_config
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "supportType": "compliance",
        })

        api = views.ConfiguredNotificationCollection(permitted_methods=("POST",))
        api.create(request)

        self._email_instance.send_custom_email.assert_not_called()
        views.build_response.assert_called_once_with(request, 400, "The provided data is not a valid JSON object")

    def test_configured_notifications_api_missing_configuration(self):
        views.EmailConfig.objects.first.return_value = None
        request = self._mock_request({
            "message": "Test message",
            "subject": "Test subject",
            "supportType": "general",
        })

        api = views.ConfiguredNotificationCollection(permitted_methods=("POST",))
        api.create(request)

        self._email_instance.send_custom_email.assert_not_called()
        views.build_response.assert_called_once_with(request, 500, "Contact-us notification configuration is not set")

    def _compliance_config(self, compliance="compliance@example.org"):
        email_config = MagicMock()
        email_config.contact_us_compliance = compliance
        views.EmailConfig.objects.first.return_value = email_config
        return email_config

    def _mock_provider(self, email="provider@example.org"):
        response = MagicMock()
        contact_medium = []
        if email is not None:
            contact_medium.append({"mediumType": "Email", "characteristic": {"emailAddress": email}})

        response.json.return_value = {
            "id": "urn:organization:1",
            "tradingName": "Provider <Inc>",
            "contactMedium": contact_medium,
        }
        views.requests.get.return_value = response

    def _compliance_request(self, **overrides):
        body = {
            "recipient": "urn:organization:1",
            "product": {"id": "urn:product:1", "name": "My <Product>"},
        }
        body.update(overrides)
        return self._mock_request(body)

    def test_compliance_notification_sends_to_compliance_team_and_provider(self):
        self._compliance_config()
        self._mock_provider()
        request = self._compliance_request()

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        calls = self._email_instance.send_custom_email.call_args_list
        self.assertEqual(2, len(calls))

        recipient, subject, message = calls[0][0]
        self.assertEqual("compliance@example.org", recipient)
        self.assertEqual("New compliance validation request", subject)
        self.assertIn("My &lt;Product&gt; [urn:product:1]", message)
        self.assertIn("Provider &lt;Inc&gt;", message)
        self.assertIn("provider@example.org", message)

        recipient, subject, message = calls[1][0]
        self.assertEqual("provider@example.org", recipient)
        self.assertEqual("Compliance validation request received", subject)
        self.assertIn("Dear partner", message)
        self.assertIn("My &lt;Product&gt; [urn:product:1]", message)
        self.assertIn("DOME compliance validation team", message)
        self.assertIn("mailto:compliance@example.org", message)

        views.build_response.assert_called_once_with(request, 200, "Notification sent successfully")

    def test_compliance_notification_product_reference_falls_back_to_id(self):
        self._compliance_config()
        self._mock_provider()
        request = self._compliance_request(product={"id": "urn:product:1"})

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        message = self._email_instance.send_custom_email.call_args_list[1][0][2]
        self.assertIn("<b>urn:product:1</b>", message)
        views.build_response.assert_called_once_with(request, 200, "Notification sent successfully")

    @parameterized.expand([
        ("missing_recipient", {"recipient": None}),
        ("empty_recipient", {"recipient": " "}),
        ("missing_product", {"product": None}),
        ("product_not_object", {"product": "urn:product:1"}),
        ("product_without_reference", {"product": {"description": "No id or name"}}),
        ("product_invalid_name", {"product": {"name": 3}}),
    ])
    def test_compliance_notification_invalid_body(self, name, overrides):
        self._compliance_config()
        self._mock_provider()
        body = {
            "recipient": "urn:organization:1",
            "product": {"id": "urn:product:1"},
        }
        body.update({k: v for k, v in overrides.items() if v is not None})
        for key in [k for k, v in overrides.items() if v is None]:
            del body[key]

        request = self._mock_request(body)
        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        self._email_instance.send_custom_email.assert_not_called()
        views.build_response.assert_called_once_with(request, 400, "The provided data is not a valid JSON object")

    def _assert_only_provider_notified(self, request):
        calls = self._email_instance.send_custom_email.call_args_list
        self.assertEqual(1, len(calls))

        recipient, subject, message = calls[0][0]
        self.assertEqual("provider@example.org", recipient)
        self.assertEqual("Compliance validation request received", subject)
        self.assertIn("Dear partner", message)
        self.assertNotIn("mailto:", message)
        views.build_response.assert_called_once_with(request, 200, "Notification sent to the provider only")

    def _assert_only_compliance_notified(self, request):
        calls = self._email_instance.send_custom_email.call_args_list
        self.assertEqual(1, len(calls))

        recipient, subject, message = calls[0][0]
        self.assertEqual("compliance@example.org", recipient)
        self.assertEqual("New compliance validation request", subject)
        self.assertIn("the provider has not been notified", message)
        views.build_response.assert_called_once_with(
            request, 200, "Notification sent to the compliance team only"
        )

    def test_compliance_notification_missing_configuration_still_notifies_provider(self):
        views.EmailConfig.objects.first.return_value = None
        self._mock_provider()
        request = self._compliance_request()

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        self._assert_only_provider_notified(request)

    def test_compliance_notification_missing_compliance_recipient_still_notifies_provider(self):
        self._compliance_config(compliance="")
        self._mock_provider()
        request = self._compliance_request()

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        self._assert_only_provider_notified(request)

    def test_compliance_notification_compliance_email_error_still_notifies_provider(self):
        self._compliance_config()
        self._mock_provider()
        self._email_instance.send_custom_email.side_effect = [Exception("Email service error"), None]
        request = self._compliance_request()

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        calls = self._email_instance.send_custom_email.call_args_list
        self.assertEqual(2, len(calls))
        self.assertEqual("compliance@example.org", calls[0][0][0])
        self.assertEqual("provider@example.org", calls[1][0][0])
        self.assertIn("mailto:compliance@example.org", calls[1][0][2])
        views.build_response.assert_called_once_with(request, 200, "Notification sent to the provider only")

    def test_compliance_notification_party_not_found_still_notifies_compliance(self):
        self._compliance_config()
        views.requests.get.side_effect = Exception("Not found")
        request = self._compliance_request()

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        self._assert_only_compliance_notified(request)
        self.assertIn("urn:organization:1", self._email_instance.send_custom_email.call_args[0][2])

    def test_compliance_notification_provider_without_email_still_notifies_compliance(self):
        self._compliance_config()
        self._mock_provider(email=None)
        request = self._compliance_request()

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        self._assert_only_compliance_notified(request)
        self.assertIn("Provider &lt;Inc&gt;", self._email_instance.send_custom_email.call_args[0][2])

    def test_compliance_notification_provider_email_error_reports_compliance_only(self):
        self._compliance_config()
        self._mock_provider()
        self._email_instance.send_custom_email.side_effect = [None, Exception("Email service error")]
        request = self._compliance_request()

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        self.assertEqual(2, self._email_instance.send_custom_email.call_count)
        views.build_response.assert_called_once_with(
            request, 200, "Notification sent to the compliance team only"
        )

    def test_compliance_notification_nothing_sent(self):
        self._compliance_config()
        self._mock_provider()
        self._email_instance.send_custom_email.side_effect = Exception("Email service error")
        request = self._compliance_request()

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        self.assertEqual(2, self._email_instance.send_custom_email.call_count)
        views.build_response.assert_called_once_with(request, 500, "Error sending notification email")

    def test_compliance_notification_no_recipients_available(self):
        self._compliance_config(compliance="")
        self._mock_provider(email=None)
        request = self._compliance_request()

        views.ComplianceNotificationCollection(permitted_methods=("POST",)).create(request)

        self._email_instance.send_custom_email.assert_not_called()
        views.build_response.assert_called_once_with(request, 500, "Error sending notification email")

    def test_notification_config_read_includes_contact_us_destinations(self):
        email_config = MagicMock()
        email_config.smtp_server = "smtp.example.org"
        email_config.smtp_port = 587
        email_config.email = "source@example.org"
        email_config.email_user = "smtp-user"
        email_config.contact_us_general = "general@example.org"
        email_config.contact_us_technical = "technical@example.org"
        email_config.contact_us_onboarding = "onboarding@example.org"
        email_config.contact_us_legal = "legal@example.org"
        email_config.contact_us_compliance = "compliance@example.org"

        views.EmailConfig.objects.first.return_value = email_config

        request = self._mock_request({}, method="GET", is_staff=True)
        request.path = "/charging/api/orderManagement/notify/config"

        api = views.NotificationConfigCollection(permitted_methods=("GET",))
        api.read(request)

        views.JsonResponse.assert_called_once_with(200, {
            "smtpServer": "smtp.example.org",
            "smtpPort": "587",
            "email": "source@example.org",
            "emailUser": "smtp-user",
            "hasPassword": True,
            "contactUsDestinations": self._contact_us_destinations(),
        })

    def test_notification_config_create_persists_contact_us_destinations(self):
        email_config = MagicMock()
        views.EmailConfig.objects.first.return_value = email_config

        request = self._mock_request({
            "smtpServer": "smtp.example.org",
            "smtpPort": "587",
            "email": "source@example.org",
            "emailUser": "smtp-user",
            "emailPassword": "secret",
            "contactUsDestinations": self._contact_us_destinations(),
        }, is_staff=True)
        request.path = "/charging/api/orderManagement/notify/config"

        api = views.NotificationConfigCollection(permitted_methods=("POST",))
        api.create(request)

        self.assertEqual("smtp.example.org", email_config.smtp_server)
        self.assertEqual(587, email_config.smtp_port)
        self.assertEqual("source@example.org", email_config.email)
        self.assertEqual("smtp-user", email_config.email_user)
        self.assertEqual("secret", email_config.email_password)
        self.assertEqual("general@example.org", email_config.contact_us_general)
        self.assertEqual("technical@example.org", email_config.contact_us_technical)
        self.assertEqual("onboarding@example.org", email_config.contact_us_onboarding)
        self.assertEqual("legal@example.org", email_config.contact_us_legal)
        email_config.save.assert_called_once_with()
        views.build_response.assert_called_once_with(request, 201, "Notification configuration created/updated successfully")

    def test_notification_config_create_rejects_invalid_contact_us_destinations(self):
        views.EmailConfig.objects.first.return_value = None
        request = self._mock_request({
            "smtpServer": "smtp.example.org",
            "smtpPort": "587",
            "email": "source@example.org",
            "emailUser": "smtp-user",
            "emailPassword": "secret",
            "contactUsDestinations": {"general": None},
        }, is_staff=True)
        request.path = "/charging/api/orderManagement/notify/config"

        api = views.NotificationConfigCollection(permitted_methods=("POST",))
        api.create(request)

        views.build_response.assert_called_once_with(request, 400, "Invalid email configuration")

    @override_settings(
        WSTOREMAILUSER="env-user", WSTOREMAILPASS="env-password",
        WSTOREMAIL="env@example.org", SMTPSERVER="smtp.env.example.org", SMTPPORT="2525",
        NOTIFICATION_RECIPIENT_EMAIL="support@example.org",
        NOTIFICATION_RECIPIENT_EMAIL_GENERAL="general@example.org",
        NOTIFICATION_RECIPIENT_EMAIL_TECHNICAL="technical@example.org",
        NOTIFICATION_RECIPIENT_EMAIL_ONBOARDING="",
        NOTIFICATION_RECIPIENT_EMAIL_LEGAL="legal@example.org",
        NOTIFICATION_RECIPIENT_EMAIL_COMPLIANCE="compliance@example.org",
    )
    @patch.object(email_config, "EmailConfig")
    def test_notification_config_get_persists_and_returns_environment_defaults(self, model):
        model.objects.first.return_value = None
        defaults = {
            "email_user": "env-user", "email_password": "env-password",
            "email": "env@example.org", "smtp_server": "smtp.env.example.org", "smtp_port": 2525,
            "contact_us_general": "general@example.org",
            "contact_us_technical": "technical@example.org",
            "contact_us_onboarding": "support@example.org",
            "contact_us_legal": "legal@example.org",
            "contact_us_compliance": "compliance@example.org",
        }
        config = MagicMock(**defaults)
        model.objects.get_or_create.return_value = (config, True)
        self._get_email_config.side_effect = email_config.get_email_config

        request = self._mock_request({}, method="GET", is_staff=True)
        views.NotificationConfigCollection(permitted_methods=("GET",)).read(request)

        model.objects.get_or_create.assert_called_once_with(defaults=defaults)
        views.JsonResponse.assert_called_once_with(200, {
            "smtpServer": "smtp.env.example.org", "smtpPort": "2525",
            "email": "env@example.org", "emailUser": "env-user",
            "hasPassword": True,
            "contactUsDestinations": self._contact_us_destinations(onboarding="support@example.org"),
        })

    def test_notification_config_get_does_not_initialize_for_non_admin(self):
        request = self._mock_request({}, method="GET", is_staff=False)
        views.NotificationConfigCollection(permitted_methods=("GET",)).read(request)
        self._get_email_config.assert_not_called()
        views.build_response.assert_called_once_with(request, 403, "Only administrators can access this resource")

    def test_notification_config_partial_update_preserves_password_and_other_fields(self):
        for password_data in ({}, {"emailPassword": ""}):
            with self.subTest(password_data=password_data):
                config = MagicMock(
                    smtp_server="smtp.example.org", smtp_port=587,
                    email="source@example.org", email_user="smtp-user", email_password="secret",
                    contact_us_general="general@example.org", contact_us_technical="technical@example.org",
                )
                views.EmailConfig.objects.first.return_value = config
                request = self._mock_request(dict(password_data, email="new@example.org"), is_staff=True)
                views.build_response.reset_mock()

                views.NotificationConfigCollection(permitted_methods=("POST",)).create(request)

                self.assertEqual("new@example.org", config.email)
                self.assertEqual("secret", config.email_password)
                self.assertEqual("smtp.example.org", config.smtp_server)
                self.assertEqual(587, config.smtp_port)
                self.assertEqual("smtp-user", config.email_user)
                self.assertEqual("general@example.org", config.contact_us_general)
                self.assertEqual("technical@example.org", config.contact_us_technical)
                config.save.assert_called_once_with()
                views.build_response.assert_called_once_with(
                    request, 201, "Notification configuration created/updated successfully"
                )

    def test_notification_config_partial_contact_update_clears_only_explicit_empty_destination(self):
        config = MagicMock(
            email_password="secret", contact_us_general="general@example.org",
            contact_us_technical="technical@example.org", contact_us_onboarding="onboarding@example.org",
            contact_us_legal="legal@example.org",
        )
        views.EmailConfig.objects.first.return_value = config
        request = self._mock_request(
            {"contactUsDestinations": {"general": "", "technical": "new@example.org"}}, is_staff=True
        )

        views.NotificationConfigCollection(permitted_methods=("POST",)).create(request)

        self.assertEqual("", config.contact_us_general)
        self.assertEqual("new@example.org", config.contact_us_technical)
        self.assertEqual("onboarding@example.org", config.contact_us_onboarding)
        self.assertEqual("legal@example.org", config.contact_us_legal)
        self.assertEqual("secret", config.email_password)
        config.save.assert_called_once_with()

    def test_notification_config_replaces_password_when_provided(self):
        config = MagicMock(email_password="old-password")
        views.EmailConfig.objects.first.return_value = config
        request = self._mock_request({"emailPassword": "new-password"}, is_staff=True)

        views.NotificationConfigCollection(permitted_methods=("POST",)).create(request)

        self.assertEqual("new-password", config.email_password)
        config.save.assert_called_once_with()

    def test_notification_config_creation_accepts_optional_contact_destinations(self):
        for contact_data in ({}, {"contactUsDestinations": {}}, {"contactUsDestinations": {"general": ""}}):
            with self.subTest(contact_data=contact_data):
                views.EmailConfig.reset_mock()
                views.EmailConfig.objects.first.return_value = None
                data = dict(contact_data, smtpServer="smtp.example.org", smtpPort="587", email="source@example.org",
                            emailUser="smtp-user", emailPassword="secret")
                request = self._mock_request(data, is_staff=True)

                views.NotificationConfigCollection(permitted_methods=("POST",)).create(request)

                expected = dict(smtp_server="smtp.example.org", smtp_port=587, email="source@example.org",
                                email_user="smtp-user", email_password="secret")
                if contact_data.get("contactUsDestinations"):
                    expected["contact_us_general"] = ""
                views.EmailConfig.assert_called_once_with(**expected)
                views.EmailConfig.return_value.save.assert_called_once_with()

    def test_notification_config_creation_requires_password_and_smtp_fields(self):
        complete = dict(smtpServer="smtp.example.org", smtpPort=587, email="source@example.org",
                        emailUser="smtp-user", emailPassword="secret")
        for field in complete:
            for value in (None, ""):
                with self.subTest(field=field, value=value):
                    views.EmailConfig.reset_mock()
                    views.build_response.reset_mock()
                    views.EmailConfig.objects.first.return_value = None
                    data = complete.copy()
                    if value is None:
                        del data[field]
                    else:
                        data[field] = value
                    request = self._mock_request(data, is_staff=True)

                    views.NotificationConfigCollection(permitted_methods=("POST",)).create(request)

                    views.EmailConfig.assert_not_called()
                    views.build_response.assert_called_once_with(request, 400, "Invalid email configuration")

    def test_notification_config_invalid_updates_do_not_save_or_modify_existing_values(self):
        invalid_bodies = [
            [], None, {"emailPassword": None}, {"emailPassword": 123}, {"smtpServer": ""},
            {"smtpPort": 0}, {"smtpPort": 65536}, {"smtpPort": True}, {"smtpPort": 1.5},
            {"smtpPort": "invalid"}, {"contactUsDestinations": None}, {"contactUsDestinations": []},
            {"contactUsDestinations": {"general": None}}, {"contactUsDestinations": {"unknown": ""}},
            {"email": "new@example.org", "emailPassword": None},
        ]
        for body in invalid_bodies:
            with self.subTest(body=body):
                config = MagicMock(email="original@example.org", email_password="secret")
                views.EmailConfig.objects.first.return_value = config
                views.build_response.reset_mock()
                request = self._mock_request(body, is_staff=True)

                views.NotificationConfigCollection(permitted_methods=("POST",)).create(request)

                self.assertEqual("original@example.org", config.email)
                self.assertEqual("secret", config.email_password)
                config.save.assert_not_called()
                views.build_response.assert_called_once_with(request, 400, "Invalid email configuration")

    def test_notification_config_get_reports_missing_password_without_exposing_it(self):
        config = MagicMock(email_password="")
        views.EmailConfig.objects.first.return_value = config
        request = self._mock_request({}, method="GET", is_staff=True)

        views.NotificationConfigCollection(permitted_methods=("GET",)).read(request)

        data = views.JsonResponse.call_args[0][1]
        self.assertIs(False, data["hasPassword"])
        self.assertNotIn("emailPassword", data)

    def test_notification_config_update_requires_password_when_none_is_stored(self):
        config = MagicMock(email_password="")
        views.EmailConfig.objects.first.return_value = config
        request = self._mock_request({"email": "new@example.org"}, is_staff=True)

        views.NotificationConfigCollection(permitted_methods=("POST",)).create(request)

        config.save.assert_not_called()
        views.build_response.assert_called_once_with(request, 400, "Invalid email configuration")

    def test_smtp_connection_test_uses_saved_config_without_request_body(self):
        request = self._mock_request({}, is_staff=True)
        request.body = b""
        request.META = {}

        views.NotificationConfigConnectionTest(permitted_methods=("POST",)).create(request)

        views.NotificationsHandler.assert_called_once_with()
        self._email_instance.test_connection.assert_called_once_with()
        self._email_instance.send_custom_email.assert_not_called()
        views.EmailConfig.assert_not_called()
        views.build_response.assert_called_once_with(request, 200, "SMTP connection and authentication succeeded")

    def test_smtp_connection_test_does_not_use_configuration_overrides(self):
        request = self._mock_request({"smtpServer": "unsaved.example.org", "emailPassword": "unsaved"}, is_staff=True)

        views.NotificationConfigConnectionTest(permitted_methods=("POST",)).create(request)

        views.NotificationsHandler.assert_called_once_with()
        self._email_instance.test_connection.assert_called_once_with()
        views.EmailConfig.assert_not_called()

    def test_smtp_connection_test_requires_administrator(self):
        request = self._mock_request({}, is_staff=False)

        views.NotificationConfigConnectionTest(permitted_methods=("POST",)).create(request)

        views.NotificationsHandler.assert_not_called()
        views.build_response.assert_called_once_with(request, 403, "Only administrators can access this resource")

    def test_smtp_connection_test_requires_authentication(self):
        request = self._mock_request({}, is_staff=True)
        request.user.is_anonymous = True

        response = views.NotificationConfigConnectionTest(permitted_methods=("POST",)).create(request)

        views.NotificationsHandler.assert_not_called()
        self.assertEqual(401, response.status_code)

    def test_smtp_connection_test_returns_controlled_errors(self):
        failures = [
            (ImproperlyConfigured("secret"), 400, "Email configuration is missing or invalid"),
            (ValueError("secret"), 400, "Email configuration is missing or invalid"),
            (TimeoutError("secret"), 504, "SMTP connection timed out"),
            (smtplib.SMTPAuthenticationError(535, b"secret"), 502, "SMTP authentication failed"),
            (smtplib.SMTPNotSupportedError("secret"), 502,
             "SMTP server does not support required TLS or authentication"),
            (ssl.SSLError("secret"), 502, "SMTP TLS negotiation failed"),
            (smtplib.SMTPConnectError(421, b"secret"), 502, "Could not connect to the SMTP server"),
            (ConnectionRefusedError("secret"), 502, "Could not connect to the SMTP server"),
        ]
        for error, status, message in failures:
            with self.subTest(error=type(error).__name__):
                self._email_instance.test_connection.side_effect = error
                views.build_response.reset_mock()
                request = self._mock_request({}, is_staff=True)

                views.NotificationConfigConnectionTest(permitted_methods=("POST",)).create(request)

                views.build_response.assert_called_once_with(request, status, message)

    def test_smtp_connection_test_handles_missing_saved_config(self):
        views.NotificationsHandler.side_effect = ImproperlyConfigured("Missing email configuration")
        request = self._mock_request({}, is_staff=True)

        views.NotificationConfigConnectionTest(permitted_methods=("POST",)).create(request)

        views.build_response.assert_called_once_with(request, 400, "Email configuration is missing or invalid")
