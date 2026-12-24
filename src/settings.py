# -*- coding: utf-8 -*-

# Copyright (c) 2013 CoNWeT Lab., Universidad Politécnica de Madrid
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

from os import environ, path

from wstore.store_commons.utils.env import env_bool
from services_settings import *

DEBUG = env_bool("BAE_CB_DEBUG", False)
TEMPLATE_DEBUG = DEBUG

ALLOWED_HOSTS = ["*"]

ADMINS = (
    # ('Your Name', 'your_email@example.com'),
)

MANAGERS = ADMINS

DATABASES = {
    "default": {
        "ENGINE": "djongo",
        "NAME": "wstore_db",
        "ENFORCE_SCHEMA": False,
        "CLIENT": {
            "host": "localhost",
            # 'username': 'mongoadmin',
            # 'password': 'mongopass'
        },
    }
}

BASEDIR = path.dirname(path.abspath(__file__))

DATA_UPLOAD_MAX_MEMORY_SIZE = 52428800

PLUGIN_EXPANDED_MAX_BYTES = int(environ.get("BAE_CB_PLUGIN_EXPANDED_MAX_BYTES", 100 * 1024 * 1024))
PLUGIN_ARCHIVE_MAX_ENTRIES = int(environ.get("BAE_CB_PLUGIN_ARCHIVE_MAX_ENTRIES", 1000))

STORE_NAME = "WStore"
AUTH_PROFILE_MODULE = "wstore.models.UserProfile"

ADMIN_ROLE = "admin"
PROVIDER_ROLE = "Seller"
CUSTOMER_ROLE = "Buyer"
SELLER_OPERATOR_ROLE = "SellerOperator"
BUYER_OPERATOR_ROLE = "BuyerOperator"


LOGGING = {
    "version": 1,
    "disable_existing-loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname: <8} [{asctime}]: ({module}) {message}",
            "style": "{",
        }
    },
    "handlers": {
        "console": {
            "level": "DEBUG" if DEBUG else "INFO",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
        # "file": {
        #     "level": "DEBUG" if DEBUG else "INFO",
        #     "class": "logging.FileHandler",
        #     "filename": "logging/debug.log",
        #     "formatter": "verbose",
        # },
    },
    "loggers": {
        "django.request": {
            "handlers": ["console"],
            "propagate": True,
            "level": "DEBUG",
        },
        "wstore.default_logger": {
            "handlers": ["console"],
            "propagate": True,
            "level": "DEBUG",
        },
    },
}

CHARGE_PERIODS = {
    "day": 1,  # One day
    "week": 7,  # One week
    "month": 30,  # One month
    "quarter": 90,  # Three months
    "year": 365,  # One year
    "quinquennial": 1825,  # Five years
}

CURRENCY_CODES = [
    ("AUD", "Australia Dollar"),
    ("BRL", "Brazil Real"),
    ("CAD", "Canada Dollar"),
    ("CHF", "Switzerland Franc"),
    ("CZK", "Czech Republic Koruna"),
    ("DKK", "Denmark Krone"),
    ("EUR", "Euro"),
    ("GBP", "United Kingdom Pound"),
    ("HKD", "Hong Kong Dollar"),
    ("HUF", "Hungary Forint"),
    ("ILS", "Israel Shekel"),
    ("JPY", "Japan Yen"),
    ("MXN", "Mexico Peso"),
    ("MYR", "Malaysia Ringgit"),
    ("NOK", "Norway Krone"),
    ("NZD", "New Zealand Dollar"),
    ("PHP", "Philippines Peso"),
    ("PLN", "Poland Zloty"),
    ("RUB", "Russia Ruble"),
    ("SEK", "Sweden Krona"),
    ("SGD", "Singapore Dollar"),
    ("THB", "Thailand Baht"),
    ("TRY", "Turkey Lira"),
    ("TWD", "Taiwan New Dollar"),
    ("USD", "US Dollar"),
]

# Absolute filesystem path to the directory that will hold user-uploaded files.
MEDIA_DIR = "media/"
MEDIA_ROOT = path.join(BASEDIR, MEDIA_DIR)
BILL_ROOT = path.join(MEDIA_ROOT, "bills")

# URL that handles the media served from MEDIA_ROOT.
MEDIA_URL = "/charging/media/"

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    # 'django.contrib.messages',
    # 'django.contrib.admin',
    # 'wstore.store_commons',
    "wstore",
    # 'wstore.charging_engine',
    "django_crontab",
    # 'django_nose'
]

# Make this unique, and don't share it with anybody.
SECRET_KEY = "8p509oqr^68+z)y48_*pv!ceun)gu7)yw6%y9j2^0=o14)jetr"

TEMPLATE_CONTEXT_PROCESSORS = (
    "django.contrib.auth.context_processors.auth",
    "django.core.context_processors.debug",
    "django.core.context_processors.i18n",
    "django.core.context_processors.media",
    "django.core.context_processors.request",
    "django.core.context_processors.static",
)

# List of callables that know how to import templates from various sources.
TEMPLATE_LOADERS = (
    "django.template.loaders.filesystem.Loader",
    "django.template.loaders.app_directories.Loader",
)

WSTOREMAILUSER = "email_user"
WSTOREMAIL = "wstore@email.com"
WSTOREMAILPASS = "wstore_email_passwd"
SMTPSERVER = "wstore_smtp_server"
SMTPPORT = 587


MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "wstore.store_commons.middleware.AuthenticationMiddleware",
]

ROOT_URLCONF = "urls"

# Python dotted path to the WSGI application used by Django's runserver.
WSGI_APPLICATION = "wsgi.application"

# Payment method determines the payment gateway to be used
# Allowed values: paypal (default), stripe, None
PAYMENT_METHOD = "dpas"

AUTHENTICATION_BACKENDS = ("django.contrib.auth.backends.ModelBackend",)

TEST_RUNNER = "django_nose.NoseTestSuiteRunner"

# Accounting collection and billing/payment schedules for the local billing engine.
CRONJOBS = [
    ("0 0 * * *", "django.core.management.call_command", ["accounting_scheduler"]),
    # ("0 6 * * *", "django.core.management.call_command", ["resend_cdrs"]),
    # ("0 4 * * *", "django.core.management.call_command", ["resend_upgrade"]),
    # Recurring billing: creates new CustomerBills for expired billing periods (off-peak hours)
    ("0 22 * * *", "django.core.management.call_command", ["billing_scheduler"]),
    ("0 1 * * *", "django.core.management.call_command", ["billing_scheduler"]),
    ("0 5 * * *", "django.core.management.call_command", ["billing_scheduler"]),
    # Payment scheduler: charges/settles 'new' CustomerBills, ~1h after billing runs
    ("0 23 * * *", "django.core.management.call_command", ["payment_scheduler"]),
    ("0 6 * * *", "django.core.management.call_command", ["payment_scheduler"]),
    ("0 3 * * *", "django.core.management.call_command", ["retry_pending_terminations"]),
] if environ.get("BAE_CB_BILLING_ENGINE", "local") == "local" else [
    ("0 3 * * *", "django.core.management.call_command", ["retry_pending_terminations"]),
]

# cron starts the jobs with an empty environment: the entrypoint saves the one of the
# container in this file, and the output of the jobs goes to the log of the container
CRON_ENV_FILE = environ.get("BAE_CB_CRON_ENV_FILE")
if CRON_ENV_FILE:
    CRONTAB_COMMAND_PREFIX = f". {CRON_ENV_FILE} &&"
    CRONTAB_COMMAND_SUFFIX = ">> /proc/1/fd/1 2>&1"

CLIENTS = {
    "paypal": "wstore.charging_engine.payment_client.paypal_client.PayPalClient",
    "stripe": "wstore.charging_engine.payment_client.stripe_client.StripeClient",
    "dpas": "wstore.charging_engine.payment_client.dpas_client.DpasClient",
    "redsys": "wstore.charging_engine.payment_client.redsys_client.RedsysClient",
    None: "wstore.charging_engine.payment_client.payment_client.PaymentClient",
}

NOTIF_CERT_FILE = None
NOTIF_CERT_KEY_FILE = None
NOTIFICATION_RECIPIENT_EMAIL = None
NOTIFICATION_RECIPIENT_EMAIL_GENERAL = None
NOTIFICATION_RECIPIENT_EMAIL_TECHNICAL = None
NOTIFICATION_RECIPIENT_EMAIL_ONBOARDING = None
NOTIFICATION_RECIPIENT_EMAIL_LEGAL = None
NOTIFICATION_RECIPIENT_EMAIL_COMPLIANCE = None

PROPAGATE_TOKEN = True
FEDERATION_ENABLED = False


DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

OPERATOR_ID = ''
RELATED_PARTY_SCHEMA_LOCATION="https://raw.githubusercontent.com/DOME-Marketplace/tmf-api/refs/heads/main/DOME/ShareableEntity.schema.json"


# =====================================
# ENVIRONMENT SETTINGS
# =====================================

DATABASES["default"]["NAME"] = environ.get("BAE_CB_MONGO_DB", DATABASES["default"]["NAME"])

env_auth_mechanism = environ.get("BAE_CB_MONGO_AUTH_MECHANISM", None)
if env_auth_mechanism is not None:
    DATABASES["default"]["CLIENT"]["authMechanism"] = env_auth_mechanism

env_user = environ.get("BAE_CB_MONGO_USER", None)
if env_user is not None:
    DATABASES["default"]["CLIENT"]["username"] = env_user
    DATABASES["default"]["CLIENT"]["authSource"] = DATABASES["default"]["NAME"]

env_pass = environ.get("BAE_CB_MONGO_PASS", None)
if env_pass is not None:
    DATABASES["default"]["CLIENT"]["password"] = env_pass

env_host = environ.get("BAE_CB_MONGO_SERVER", None)
if env_host is not None:
    DATABASES["default"]["CLIENT"]["host"] = env_host

env_port = environ.get("BAE_CB_MONGO_PORT", None)
if env_port is not None:
    DATABASES["default"]["CLIENT"]["port"] = int(env_port)


DATA_UPLOAD_MAX_MEMORY_SIZE = int(environ.get("BAE_CB_MAX_UPLOAD_SIZE", DATA_UPLOAD_MAX_MEMORY_SIZE))

ADMIN_ROLE = environ.get("BAE_LP_OAUTH2_ADMIN_ROLE", ADMIN_ROLE)
PROVIDER_ROLE = environ.get("BAE_LP_OAUTH2_SELLER_ROLE", PROVIDER_ROLE)
CUSTOMER_ROLE = environ.get("BAE_LP_OAUTH2_CUSTOMER_ROLE", CUSTOMER_ROLE)

WSTOREMAILUSER = environ.get("BAE_CB_EMAIL_USER", WSTOREMAILUSER)
WSTOREMAIL = environ.get("BAE_CB_EMAIL", WSTOREMAIL)
WSTOREMAILPASS = environ.get("BAE_CB_EMAIL_PASS", WSTOREMAILPASS)
SMTPSERVER = environ.get("BAE_CB_EMAIL_SMTP_SERVER", SMTPSERVER)
SMTPPORT = environ.get("BAE_CB_EMAIL_SMTP_PORT", SMTPPORT)
NOTIFICATION_RECIPIENT_EMAIL = environ.get("BAE_CB_NOTIFICATION_RECIPIENT_EMAIL", NOTIFICATION_RECIPIENT_EMAIL)
NOTIFICATION_RECIPIENT_EMAIL_GENERAL = environ.get(
    "BAE_CB_NOTIFICATION_RECIPIENT_EMAIL_GENERAL", NOTIFICATION_RECIPIENT_EMAIL_GENERAL
)
NOTIFICATION_RECIPIENT_EMAIL_TECHNICAL = environ.get(
    "BAE_CB_NOTIFICATION_RECIPIENT_EMAIL_TECHNICAL", NOTIFICATION_RECIPIENT_EMAIL_TECHNICAL
)
NOTIFICATION_RECIPIENT_EMAIL_ONBOARDING = environ.get(
    "BAE_CB_NOTIFICATION_RECIPIENT_EMAIL_ONBOARDING", NOTIFICATION_RECIPIENT_EMAIL_ONBOARDING
)
NOTIFICATION_RECIPIENT_EMAIL_LEGAL = environ.get(
    "BAE_CB_NOTIFICATION_RECIPIENT_EMAIL_LEGAL", NOTIFICATION_RECIPIENT_EMAIL_LEGAL
)
NOTIFICATION_RECIPIENT_EMAIL_COMPLIANCE = environ.get(
    "BAE_CB_NOTIFICATION_RECIPIENT_EMAIL_COMPLIANCE", NOTIFICATION_RECIPIENT_EMAIL_COMPLIANCE
)

PAYMENT_METHOD = environ.get("BAE_CB_PAYMENT_METHOD", PAYMENT_METHOD)

if PAYMENT_METHOD == "None":
    PAYMENT_METHOD = None

VERIFY_REQUESTS = env_bool("BAE_CB_VERIFY_REQUESTS", VERIFY_REQUESTS)

SITE = environ.get("BAE_SERVICE_HOST", SITE)
LOCAL_SITE = environ.get("BAE_CB_LOCAL_SITE", LOCAL_SITE)

CATALOG = environ.get("BAE_CB_CATALOG", CATALOG)
PARTY = environ.get("BAE_CB_PARTY", PARTY)
RESOURCE_CATALOG = environ.get("BAE_CB_RESOURCE_CATALOG", RESOURCE_CATALOG)
SERVICE_CATALOG = environ.get("BAE_CB_SERVICE_CATALOG", SERVICE_CATALOG)

INVENTORY = environ.get("BAE_CB_INVENTORY", INVENTORY)
RESOURCE_INVENTORY = environ.get("BAE_CB_RESOURCE_INVENTORY", RESOURCE_INVENTORY)
SERVICE_INVENTORY = environ.get("BAE_CB_SERVICE_INVENTORY", SERVICE_INVENTORY)

DOME_BILLING_URL = environ.get("BAE_CB_DOME_BILLING_URL", DOME_BILLING_URL)

ORDERING = environ.get("BAE_CB_ORDERING", ORDERING)

BILLING = environ.get("BAE_CB_CUSTOMER_BILL", BILLING)
ACCOUNT = environ.get("BAE_CB_BILLING", ACCOUNT)

USAGE = environ.get("BAE_CB_USAGE", USAGE)
AUTHORIZE_SERVICE = environ.get("BAE_CB_AUTHORIZE_SERVICE", AUTHORIZE_SERVICE)

PAYMENT_CLIENT = CLIENTS[PAYMENT_METHOD]

PROPAGATE_TOKEN = env_bool("BAE_CB_PROPAGATE_TOKEN", PROPAGATE_TOKEN)

AWS_ACCESS_KEY_ID = environ.get("AWS_ACCESS_KEY_ID", "")
AWS_SECRET_ACCESS_KEY = environ.get("AWS_SECRET_ACCESS_KEY", "")
BUCKET_NAME = environ.get("BUCKET_NAME", "")

ACL_ENABLED = env_bool("ACL_ENABLED", False)

AWS_ENABLED = env_bool("AWS_ENABLED", False)

BILLING_ENGINE =  environ.get("BAE_CB_BILLING_ENGINE", "local")

OPERATOR_ID = environ.get("BAE_CB_OPERATOR_ID", OPERATOR_ID)
RELATED_PARTY_SCHEMA_LOCATION = environ.get("BAE_CB_RELATED_PARTY_SCHEMA_LOCATION", RELATED_PARTY_SCHEMA_LOCATION)
DPAS_KEY = environ.get("DPAS_KEY", "")

# PAYMENT AND BILLING RECURRING
BILLING_HTTP_ENABLED = env_bool("BAE_CB_BILLING_BY_HTTP_TEST_ENABLED", False)

# Seconds to wait for another service (HTTP or SMTP) before giving up
REQUEST_TIMEOUT = float(environ.get("BAE_CB_REQUEST_TIMEOUT", "25"))
# Must be positive and shorter than each subscription's billing cycle.
PAYMENT_RECOVERY_GRACE_HOURS = float(environ.get("BAE_CB_PAYMENT_RECOVERY_GRACE_HOURS", "72"))

# CUSTOMER BILL WEBHOOK
# Seconds a processed customer bill stays in wstore_cb_queue to ignore duplicate
# deliveries (TMForum sends one per registered hub). Expired entries are removed by
# a TTL index; a duplicate arriving after the window is processed again.
CB_WEBHOOK_DEDUP_WINDOW = int(environ.get("BAE_CB_WEBHOOK_DEDUP_WINDOW", "3600"))
