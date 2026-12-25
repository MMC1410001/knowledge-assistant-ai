"""MongoDB connection. Customers and chats are stored in config.MONGO_DB."""
import urllib.parse

from . import config

_client = None


def enabled():
    return config.STORAGE == "mongo"


def uri():
    auth = ""
    if config.MONGO_USER:
        auth = f"{urllib.parse.quote_plus(config.MONGO_USER)}:{urllib.parse.quote_plus(config.MONGO_PASSWORD)}@"
    return f"mongodb://{auth}{config.MONGO_HOST}/?authSource={urllib.parse.quote_plus(config.MONGO_AUTH_SOURCE)}"


def database():
    global _client
    if _client is None:
        from pymongo import MongoClient
        _client = MongoClient(uri(), serverSelectionTimeoutMS=8000)
    return _client[config.MONGO_DB]


def customers():
    return database()["customers"]


def chats():
    return database()["chats"]


def ping():
    try:
        database().client.admin.command("ping")
        return True, ""
    except Exception as e:  # report, do not raise: the health check shows it
        return False, f"{type(e).__name__}: {str(e)[:200]}"
