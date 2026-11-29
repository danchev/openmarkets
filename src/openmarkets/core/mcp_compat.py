"""Isolate MCP SDK 2.x generated-model adaptation from server composition.

The SDK generates tool argument models from function signatures. OpenMarkets
updates those models so runtime validation and advertised schemas both reject
unknown fields and restrict sources to those enabled for this server.
"""

from typing import Any, Literal

from mcp.server import MCPServer
from pydantic import BaseModel


def configure_tool_arguments(server: MCPServer, source_choices: dict[str, tuple[str, ...]] | None = None) -> None:
    """Configure registered SDK tools; incompatible SDK structures fail startup.

    Access to the server's private manager and generated function metadata lives
    here. ToolManager.list_tools() supplies a snapshot, avoiding its private
    registry dictionary. Non-SDK registration spies require no adaptation.
    """
    if not isinstance(server, MCPServer):
        return
    manager = getattr(server, "_tool_manager", None)
    list_tools = getattr(manager, "list_tools", None)
    if not callable(list_tools):
        raise RuntimeError("The MCP SDK tool manager is unavailable; cannot enforce strict arguments")
    registered = list_tools()
    if not isinstance(registered, list):
        raise RuntimeError("The MCP SDK returned an unsupported tool listing; cannot enforce strict arguments")
    for tool in registered:
        argument_model = getattr(getattr(tool, "fn_metadata", None), "arg_model", None)
        if not isinstance(argument_model, type) or not issubclass(argument_model, BaseModel):
            raise RuntimeError("The MCP SDK argument model is unavailable; cannot enforce strict arguments")
        choices = (source_choices or {}).get(tool.name)
        if choices is not None:
            if not choices or "source" not in argument_model.model_fields:
                raise RuntimeError(f"Invalid source contract for MCP tool {tool.name}")
            literal_factory: Any = Literal
            source_annotation: Any = literal_factory[choices] | type(None)
            argument_model.model_fields["source"].annotation = source_annotation
        argument_model.model_config["extra"] = "forbid"
        argument_model.model_rebuild(force=True)
        tool.parameters = argument_model.model_json_schema(by_alias=True)
