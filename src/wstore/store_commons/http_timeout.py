from django.conf import settings
from requests.adapters import HTTPAdapter

_original_send = HTTPAdapter.send


def _send_with_timeout(adapter, request, **kwargs):
    if kwargs.get("timeout") is None:
        kwargs["timeout"] = settings.REQUEST_TIMEOUT
    return _original_send(adapter, request, **kwargs)


def install_default_timeout():
    """requests waits forever unless a timeout is given"""
    HTTPAdapter.send = _send_with_timeout
