import json
import logging
import sys
from pathlib import Path

from mcp.server.transport_security import TransportSecuritySettings

from openmarkets.core.config import Settings, get_settings
from openmarkets.core.dependencies import MissingProviderDependencyError
from openmarkets.core.mcpserver import MCPServer, _parse_allowed_origins, create_mcp, export_schema

logger = logging.getLogger(__name__)


def run_stdio_server(mcp: MCPServer) -> None:
    """
    Runs the MCP server using stdio transport.

    Args:
        mcp: MCP server instance.

    Raises:
        Exception: If the server encounters an error during runtime.
    """
    try:
        mcp.run()
    except Exception:
        logger.exception("Server encountered an error during stdio runtime.")
        raise


def run_http_server(mcp: MCPServer, settings: Settings) -> None:
    """Run Streamable HTTP using validated application settings.

    DNS-rebinding protection is enabled by default. Operators behind a
    trusted reverse proxy may explicitly disable it through configuration.

    The SDK owns transport lifecycle and signal handling. Exceptions that
    escape its runner are logged and converted to process exit codes here.
    """
    allowed_hosts = _parse_allowed_origins(settings.http_allowed_hosts)
    cors_origins = _parse_allowed_origins(settings.cors_allow_origins)
    allowed_origins = ["http://127.0.0.1:*", "http://localhost:*"] if "*" in cors_origins else cors_origins
    try:
        mcp.run(
            transport="streamable-http",
            host=settings.host,
            port=settings.port,
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=settings.dns_rebinding_protection_enabled,
                allowed_hosts=allowed_hosts,
                allowed_origins=allowed_origins,
            ),
            stateless_http=settings.http_stateless,
        )
    except KeyboardInterrupt:
        logger.info(msg="Server shutdown requested by user.")
        sys.exit(0)
    except Exception:
        logger.exception("Server encountered an error during HTTP runtime.")
        sys.exit(1)


def main() -> None:
    """
    Orchestrates the startup of the Open Markets MCP server based on transport type.

    Logging is directed to stderr: with stdio transport, stdout carries the
    JSON-RPC protocol stream and must not receive log output.

    Returns:
        None
    """
    log_format = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    # Reading settings imports plugin manifests. Logging is configured first, so that
    # what they log is formatted and cannot configure the root logger in our place.
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format=log_format)
    try:
        # Validating the selection already refuses a named provider whose dependencies are missing.
        settings = get_settings(tuple(sys.argv[1:]))
        if settings.debug:
            logging.getLogger().setLevel(logging.DEBUG)
        mcp = create_mcp(settings)
    except MissingProviderDependencyError as exc:
        logger.error("%s", exc)
        raise SystemExit(2) from None

    try:
        if settings.export_schema:
            schema = export_schema(mcp)
            schema_json = json.dumps(schema, indent=2)
            if settings.export_schema == "-":
                print(schema_json)
            else:
                out_path = Path(settings.export_schema)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(schema_json, encoding="utf-8")
                logger.info("Exported %d tool schemas to %s", len(schema), settings.export_schema)
            sys.exit(0)

        if settings.transport == "stdio":
            run_stdio_server(mcp)
        elif settings.transport == "http":
            run_http_server(mcp, settings)
        else:
            logger.error(f"Unsupported transport type: {settings.transport}")
            sys.exit(2)
    finally:
        # Lifespans normally close the runtime too; close() is idempotent and
        # also covers schema export and failures before a transport starts.
        mcp.close()


if __name__ == "__main__":
    main()
