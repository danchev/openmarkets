"""Compatibility launcher for the OpenMarkets server."""


def main() -> None:
    """Delegate execution without starting a server while importing this module."""
    from openmarkets.core.server import main as run_server

    run_server()


if __name__ == "__main__":
    main()
