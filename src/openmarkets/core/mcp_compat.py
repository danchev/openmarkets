"""Isolate MCP SDK 2.x generated-model adaptation from server composition.

The SDK generates tool argument models from function signatures. OpenMarkets
updates those models so runtime validation and advertised schemas both reject
unknown fields and restrict sources to those enabled for this server.
"""

from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from pydantic import BaseModel, TypeAdapter


class ToolConfigurationError(RuntimeError):
    """One registered tool cannot be given its published argument contract."""

    def __init__(self, tool_name: str, reason: str):
        super().__init__(reason)
        self.tool_name = tool_name


def registered_tools(server: MCPServer) -> dict[str, Any] | None:
    """Callables the SDK will dispatch to, by published name; None for a non-SDK registration spy."""
    if not isinstance(server, MCPServer):
        return None
    manager = getattr(server, "_tool_manager", None)
    list_tools = getattr(manager, "list_tools", None)
    if not callable(list_tools):
        raise RuntimeError("The MCP SDK tool manager is unavailable; cannot verify published tools")
    registered = list_tools()
    if not isinstance(registered, list):
        raise RuntimeError("The MCP SDK returned an unsupported tool listing; cannot verify published tools")
    return {tool.name: getattr(tool, "fn", None) for tool in registered}


def configure_tool_arguments(server: MCPServer, source_choices: dict[str, tuple[str, ...]] | None = None) -> None:
    """Configure registered SDK tools; incompatible SDK structures fail startup.

    Access to the server's private manager and generated function metadata lives
    here. ToolManager.list_tools() supplies a snapshot, avoiding its private
    registry dictionary. Non-SDK registration spies require no adaptation. A
    tool that cannot be configured raises ToolConfigurationError naming it.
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
        name = str(getattr(tool, "name", ""))
        try:
            _configure_tool(tool, (source_choices or {}).get(name))
        except Exception as exc:
            raise ToolConfigurationError(name, str(exc)) from exc


def _schemas(annotation: Any) -> tuple[Any, Any]:
    """How pydantic validates an annotation and how it describes it to clients."""
    adapter = TypeAdapter(annotation)
    return adapter.core_schema, adapter.json_schema()


def _configure_tool(tool: Any, choices: tuple[str, ...] | None) -> None:
    argument_model = getattr(getattr(tool, "fn_metadata", None), "arg_model", None)
    if not isinstance(argument_model, type) or not issubclass(argument_model, BaseModel):
        raise RuntimeError("The MCP SDK argument model is unavailable; cannot enforce strict arguments")
    if choices is not None:
        if not choices or "source" not in argument_model.model_fields:
            raise RuntimeError(f"Invalid source contract for MCP tool {tool.name}")
        # Omitting the argument must leave the choice to the server's preference order.
        if argument_model.model_fields["source"].default is not None:
            raise RuntimeError(f"Invalid source contract for MCP tool {tool.name}: source must default to None")
        literal_factory: Any = Literal
        source_annotation: Any = literal_factory[choices] | type(None)
        field = argument_model.model_fields["source"]
        if any(
            name not in (None, "source") for name in (field.alias, field.validation_alias, field.serialization_alias)
        ):
            raise RuntimeError(f"Invalid source contract for MCP tool {tool.name}: source must not have an alias")
        # Metadata outlives the new annotation. Notes are harmless; a constraint would refuse sources the schema offers.
        if field.metadata and _schemas(Annotated[source_annotation, *field.metadata]) != _schemas(source_annotation):
            raise RuntimeError(
                f"Invalid source contract for MCP tool {tool.name}: source must not carry its own constraints"
            )
        field.annotation = source_annotation
    argument_model.model_config["extra"] = "forbid"
    argument_model.model_rebuild(force=True)
    tool.parameters = argument_model.model_json_schema(by_alias=True)
