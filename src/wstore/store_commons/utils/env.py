from os import environ


def env_bool(name, default):
    """Boolean environment variable: "true" in any case is true, anything else is false"""
    value = environ.get(name)
    if value is None:
        return default
    return value.strip().lower() == "true"
