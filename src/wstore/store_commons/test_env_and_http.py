import socket
from unittest.mock import patch

import requests
from django.test import SimpleTestCase, override_settings

from wstore.apps import WstoreConfig
from wstore.store_commons.utils.env import env_bool


class EnvBoolTestCase(SimpleTestCase):
    def test_true_in_any_case(self):
        for value in ("true", "True", "TRUE", " true "):
            with patch.dict("os.environ", {"FLAG": value}):
                self.assertTrue(env_bool("FLAG", False), value)

    def test_anything_else_is_false(self):
        for value in ("false", "False", "", "no"):
            with patch.dict("os.environ", {"FLAG": value}):
                self.assertFalse(env_bool("FLAG", True), value)

    def test_default_when_not_set(self):
        with patch.dict("os.environ", {}, clear=True):
            self.assertTrue(env_bool("FLAG", True))
            self.assertFalse(env_bool("FLAG", False))


class DefaultTimeoutTestCase(SimpleTestCase):
    @override_settings(REQUEST_TIMEOUT=0.2)
    def test_request_to_a_silent_service_fails(self):
        # Accepts the connection (backlog) but never answers
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)

            with self.assertRaises(requests.exceptions.ReadTimeout):
                requests.get("http://127.0.0.1:{}/".format(server.getsockname()[1]))


class ServerProcessTestCase(SimpleTestCase):
    def test_management_commands_are_not_the_server(self):
        for argv in (["manage.py", "listplugins"], ["/opt/src/manage.py", "crontab", "run", "abc"], ["django-admin", "shell"]):
            self.assertFalse(WstoreConfig._runs_as_server(argv), argv)

    def test_server_processes(self):
        for argv in (["manage.py", "runserver"], ["/usr/local/bin/gunicorn", "wsgi:application"]):
            self.assertTrue(WstoreConfig._runs_as_server(argv), argv)
