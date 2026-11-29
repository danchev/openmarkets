"""Protocol discovery, context reads, and default tool catalogs over real stdio."""

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

pytestmark = pytest.mark.asyncio


# =========================
# E2E Server Startup and API Test
# =========================


@pytest.mark.asyncio
async def test_server_starts_and_lists_resources(mcp_server_params: StdioServerParameters):
    """
    End-to-end test to verify that the MCP server starts via stdio and basic API calls
    (prompt discovery/rendering and resource discovery/reading) succeed without errors.

    Ensures:
    - Server starts and initializes without exceptions.
    - Resource templates and prompts can be listed.
    - Registered prompts render and reference resources can be read.
    - Resource templates remain empty until a document-access use case exists.
    """
    server_params = mcp_server_params

    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            # Should not raise
            await session.initialize()

            # Ping the server
            pong = await session.send_ping()
            assert pong is not None

            # List available tools templates
            tools = await session.list_tools()
            assert hasattr(tools, "tools")
            assert isinstance(tools.tools, list)
            assert len(tools.tools) >= 60
            assert any(tool.name == "get_fast_info" for tool in tools.tools)

            # List available resource templates
            templates = await session.list_resource_templates()
            assert hasattr(templates, "resource_templates")
            assert isinstance(templates.resource_templates, list)

            # List available prompts
            prompts = await session.list_prompts()
            assert hasattr(prompts, "prompts")
            assert isinstance(prompts.prompts, list)

            assert not templates.resource_templates
            assert {prompt.name for prompt in prompts.prompts} == {"company_research", "portfolio_review"}
            rendered = await session.get_prompt("company_research", arguments={"ticker": "AAPL"})
            assert rendered.messages[0].role == "user"
            assert '"AAPL"' in rendered.messages[0].content.text
            resources = await session.list_resources()
            assert {str(resource.uri) for resource in resources.resources} == {
                "openmarkets://reference/providers",
                "openmarkets://reference/data-conventions",
            }
            reference = await session.read_resource("openmarkets://reference/providers")
            assert reference.contents[0].mime_type == "application/json"
            assert '"yahoo"' in reference.contents[0].text


@pytest.mark.parametrize("profile", [None, "overview"])
async def test_stdio_default_preserves_full_catalog_and_overview_remains_opt_in(profile):
    import json
    import sys
    from pathlib import Path

    providers = json.loads((Path(__file__).parents[1] / "fixtures/tool_providers.json").read_text())
    expected = {name for names in providers.values() for name in names}
    arguments = ["-m", "openmarkets", "--transport", "stdio"]
    if profile is not None:
        expected = json.loads((Path(__file__).parents[1] / "fixtures/tool_profiles.json").read_text())[profile]
        arguments += ["--profile", profile]
    parameters = StdioServerParameters(command=sys.executable, args=arguments)
    async with stdio_client(parameters) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert {tool.name for tool in tools.tools} == set(expected)
            if profile == "overview":
                excluded = await session.call_tool("get_info", {"ticker": "AAPL"})
                assert excluded.is_error
