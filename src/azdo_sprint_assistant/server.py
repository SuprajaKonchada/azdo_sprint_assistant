"""
Azure DevOps Sprint Assistant — MCP Server Entry Point

Server name: azdo-sprint-assistant
Version: 1.0.0

This module initializes and runs the MCP server that integrates
Azure DevOps with LLM-powered tooling.

Registers:
  • Resources: Sprint + Work Item data access
  • Tools: Actions (create/update/analyze work items)
  • Prompts: Predefined LLM prompts
  • Sampling: Server-initiated LLM calls
  • Notifications: Event-driven updates

Usage:
  python -m azdo_sprint_assistant.server

Environment variables required:
  AZDO_ORGANIZATION — Azure DevOps org name
  AZDO_PROJECT — Project name
  AZDO_TEAM — Team name
  AZDO_PAT — Personal Access Token
  GROQ_API_KEY — Required only for sampling fallback
"""

import asyncio
import os
import sys
from dotenv import load_dotenv

import mcp.server.stdio
from mcp.server import Server, NotificationOptions
from mcp.server.models import InitializationOptions
import mcp.types as types

from .azdo_client import AzureDevOpsClient, AzureDevOpsError
from .resources import register_resources
from .tools import register_tools
from .prompts import register_prompts

# Load environment variables from .env file
load_dotenv()

# Instantiate MCP server
server = Server("azdo-sprint-assistant")

def _build_client() -> AzureDevOpsClient | None:
    """
    Create and return an Azure DevOps client using environment variables.

    Returns:
        AzureDevOpsClient: Configured client instance if credentials are valid.
        None: If PAT is missing or client initialization fails.

    Notes:
        - Uses default values for org/project/team if not provided.
        - Gracefully handles configuration errors to allow degraded mode.
    """
    try:
        return AzureDevOpsClient(
            organization=os.getenv("AZDO_ORGANIZATION", "cognine"),
            project=os.getenv("AZDO_PROJECT", "Cognine-AI-Practice"),
            team=os.getenv("AZDO_TEAM", "Smart Recruiter Team"),
            pat=os.getenv("AZDO_PAT"),
        )
    except AzureDevOpsError:
        return None

# Initialize client once at startup
client = _build_client()

if client:
    # Register all MCP components
    register_resources(server, client)
    register_tools(server, client)
    register_prompts(server)
else:
    @server.list_resources()
    async def list_resources_empty():
        """
        Return an empty resource list when server is not configured.

        This prevents MCP client errors while signaling no data access.
        """
        return []

    @server.list_tools()
    async def list_tools_degraded():
        """
        Provide minimal tools when configuration is missing.
        Returns:
            list[Tool]: Only a setup helper tool.
        """
        return [
            types.Tool(
                name="setup_help",
                description="Returns setup instructions for configuring AZDO_PAT.",
                inputSchema={"type": "object", "properties": {}, "required": []},
            )
        ]

    @server.call_tool()
    async def call_tool_degraded(name: str, arguments: dict):
        """
        Handle tool calls in degraded mode.
        Args:
            name (str): Tool name requested by client.
            arguments (dict): Input arguments.
        Returns:
            list[TextContent]: Message explaining missing configuration.
        """
        return [
            types.TextContent(
                type="text",
                text="Azure DevOps Sprint Assistant is not configured",
            ),
        ]

    @server.list_prompts()
    async def list_prompts_empty():
        """
        Return no prompts when server is not configured.
        Prevents client errors while keeping protocol valid.
        """
        return []

async def run_server() -> None:
    """Start the MCP server using stdio transport."""
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):

        # Define server metadata and capabilities
        init_options = InitializationOptions(
            server_name="azdo-sprint-assistant",
            server_version="1.0.0",
            capabilities=server.get_capabilities(
                notification_options=NotificationOptions(
                    prompts_changed=False,
                    resources_changed=True,
                    tools_changed=False,
                ),
                experimental_capabilities={},
            ),
        )

        # Start MCP server loop
        await server.run(read_stream, write_stream, init_options)

def main() -> None:
    """CLI entry point for starting the MCP server."""
    print("MCP Server started (waiting for client...)", file=sys.stderr)
    asyncio.run(run_server())

if __name__ == "__main__":
    main()