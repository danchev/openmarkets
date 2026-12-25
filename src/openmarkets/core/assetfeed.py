"""AssetFeed opt-in: its tools exist only for users who set their own API key."""

import os

API_KEY_ENV = "ASSETFEED_API_KEY"


def assetfeed_api_key() -> str:
    """Return the configured key, or an empty string when AssetFeed is not set up."""
    return os.environ.get(API_KEY_ENV, "").strip()
