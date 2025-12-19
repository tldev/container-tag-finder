"""MCP (Model Context Protocol) server for container image tag queries.

This server provides tools that AI agents can use to query container
registries for tag information.
"""

import asyncio
import json

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

from .service import ImageTagService

# Create the MCP server
server = Server("container-tag-finder")

# Create service instance
service = ImageTagService()


@server.list_tools()
async def list_tools() -> list[Tool]:
    """List available tools for querying container image tags."""
    return [
        Tool(
            name="get_latest_image_tag",
            description="""Get the latest semantic version tag for a container image.

Use this when you KNOW the exact image path. Returns the latest stable
semantic version tag for use in Dockerfiles or Kubernetes manifests.

⚠️ If you DON'T know the exact image path:
- Use search_images first to find the correct org/namespace
- Or use find_image which tries multiple registries automatically
- Check the project's GitHub repo for the correct image reference

Examples:
- nginx → nginx:1.27.3
- ghcr.io/kedacore/keda → ghcr.io/kedacore/keda:2.16.1
- bitnami/redis → bitnami/redis:7.4.2
- ghcr.io/autobrr/qui → ghcr.io/autobrr/qui:v0.3.0""",
            inputSchema={
                "type": "object",
                "properties": {
                    "image": {
                        "type": "string",
                        "description": "Image reference (e.g., 'nginx', 'ghcr.io/owner/repo', 'bitnami/redis')",
                    },
                    "include_prerelease": {
                        "type": "boolean",
                        "description": "Include prerelease/RC versions (default: false)",
                        "default": False,
                    },
                    "major_version": {
                        "type": "integer",
                        "description": "Only consider tags with this major version (e.g., 3 for v3.x.x)",
                    },
                },
                "required": ["image"],
            },
        ),
        Tool(
            name="list_image_tags",
            description="""List available tags for a container image.

Returns all semantic version tags for an image, sorted from newest to oldest.
Useful when you need to see what versions are available or find a specific
version pattern.

Can filter tags by regex pattern (e.g., '^v3\\.' for v3.x versions only).""",
            inputSchema={
                "type": "object",
                "properties": {
                    "image": {
                        "type": "string",
                        "description": "Image reference (e.g., 'nginx', 'ghcr.io/owner/repo')",
                    },
                    "pattern": {
                        "type": "string",
                        "description": "Regex pattern to filter tags (e.g., '^v3\\.' or '^[0-9]+\\.[0-9]+$')",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum number of tags to return (default: 20)",
                        "default": 20,
                    },
                },
                "required": ["image"],
            },
        ),
        Tool(
            name="check_image_update",
            description="""Check if a newer version of a container image is available.

Compares a current tag to the latest available version and tells you
if an update is available and what type (major, minor, or patch).

Useful for auditing Dockerfiles or Kubernetes manifests to find outdated images.""",
            inputSchema={
                "type": "object",
                "properties": {
                    "image": {
                        "type": "string",
                        "description": "Image reference (e.g., 'nginx', 'ghcr.io/owner/repo')",
                    },
                    "current_tag": {
                        "type": "string",
                        "description": "The current tag being used (e.g., '1.25.0', 'v2.10.0')",
                    },
                },
                "required": ["image", "current_tag"],
            },
        ),
        Tool(
            name="search_images",
            description="""Search for container images by name.

⚠️ USE THIS FIRST when you don't know the exact image path!

This searches Docker Hub and returns matching images with their full names.
Use the results to find the correct org/namespace, then use find_image or
get_latest_image_tag with the full path.

IMPORTANT: GitHub Container Registry (ghcr.io) has no search API. If you suspect
an image is on GHCR, check the project's GitHub repo or documentation for the
correct image path (usually ghcr.io/org/repo).

Examples:
- "radarr" → finds linuxserver/radarr, hotio/radarr, etc.
- "redis" → finds redis (official), bitnami/redis, etc.
- "qui" → finds qompass/qui (but won't find ghcr.io/autobrr/qui - no GHCR search)""",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query (e.g., 'radarr', 'redis', 'postgres')",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum results to return (default: 5)",
                        "default": 5,
                    },
                },
                "required": ["query"],
            },
        ),
        Tool(
            name="find_image",
            description="""Find an image by name, trying multiple registries and namespaces.

BEST PRACTICE: If you only have an application name (like "qui" or "radarr"):
1. First check the project's GitHub/website to find the correct image path
2. Look for org/repo pattern (e.g., "autobrr/qui" not just "qui")
3. Then call this tool with "org/repo" format

This tool will try the name on Docker Hub, GHCR, and Quay.io:
- "radarr" → tries linuxserver/radarr, bitnami/radarr, etc.
- "autobrr/qui" → tries Docker Hub first, then ghcr.io/autobrr/qui ✓

LIMITATION: Cannot discover GHCR images without knowing the org name.
If searching for a GitHub project's image, use format: "orgname/reponame"

Examples:
- "nginx" → finds nginx:1.27.3 (official Docker Hub)
- "autobrr/qui" → finds ghcr.io/autobrr/qui:v0.3.0
- "linuxserver/radarr" → finds linuxserver/radarr:5.x.x""",
            inputSchema={
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Image name. Use 'org/repo' format for best results (e.g., 'autobrr/qui', 'linuxserver/radarr')",
                    },
                },
                "required": ["name"],
            },
        ),
    ]


@server.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    """Handle tool calls from agents."""

    if name == "get_latest_image_tag":
        image = arguments["image"]
        include_prerelease = arguments.get("include_prerelease", False)
        major_version = arguments.get("major_version")

        result = await service.get_latest(
            image=image,
            include_prerelease=include_prerelease,
            major_version=major_version,
        )

        # Format a helpful response
        if result.latest_tag:
            response = f"""Latest tag for {image}:

**Latest stable version:** {result.latest_stable or 'N/A'}
**Full reference:** `{result.full_reference}`
**Digest:** {result.digest or 'N/A'}

Recent versions (newest first):
{chr(10).join(f'- {tag}' for tag in result.all_semver_tags[:10])}

Use this in your Dockerfile or Kubernetes manifest:
```
image: {result.full_reference}
```"""
        else:
            response = f"""Could not find semantic version tags for {image}.

Registry: {result.registry}
Repository: {result.repository}

The image may use non-standard versioning or may not have any tags yet."""

        return [TextContent(type="text", text=response)]

    elif name == "list_image_tags":
        image = arguments["image"]
        pattern = arguments.get("pattern")
        limit = arguments.get("limit", 20)

        from .models import TagQuery
        query = TagQuery(
            image=image,
            filter_pattern=pattern,
            limit=limit,
            include_prerelease=True,
        )
        result = await service.get_tags(query)

        # Format response
        tag_list = "\n".join(f"- {t.name}" for t in result.tags[:limit])
        response = f"""Tags for {image}:

**Registry:** {result.registry}
**Repository:** {result.repository}
**Latest stable:** {result.latest_stable or 'N/A'}
**Latest (including prerelease):** {result.latest_semver or 'N/A'}

Available tags:
{tag_list}

Total tags returned: {len(result.tags)}"""

        return [TextContent(type="text", text=response)]

    elif name == "check_image_update":
        image = arguments["image"]
        current_tag = arguments["current_tag"]

        result = await service.compare_versions(image, current_tag)

        if result.get("update_available"):
            response = f"""🔄 **Update available for {image}**

Current: `{result['current_tag']}` ({result.get('current_version', 'N/A')})
Latest:  `{result['latest_tag']}` ({result.get('latest_version', 'N/A')})

**Update type:** {result.get('update_type', 'unknown').upper()}

{result['message']}"""
        elif result.get("update_available") is False:
            response = f"""✅ **{image} is up to date**

Current: `{result['current_tag']}`
Latest:  `{result['latest_tag']}`

{result['message']}"""
        else:
            response = f"""⚠️ **Could not compare versions for {image}**

{result['message']}"""

        return [TextContent(type="text", text=response)]

    elif name == "search_images":
        query = arguments["query"]
        limit = arguments.get("limit", 5)

        result = await service.search_images(query, limit=limit)

        if result.results:
            results_list = "\n".join(
                f"- **{r.name}** ({r.registry})"
                + (f" ⭐ {r.stars}" if r.stars else "")
                + (f" - {r.description[:60]}..." if r.description and len(r.description) > 60 else f" - {r.description}" if r.description else "")
                for r in result.results
            )
            response = f"""Search results for "{query}":

{results_list}

To get the latest version, use `get_latest_image_tag` with the full image name."""
        else:
            response = f"""No images found for "{query}".

Try a different search term or check the spelling."""

        return [TextContent(type="text", text=response)]

    elif name == "find_image":
        image_name = arguments["name"]

        result = await service.find_image(image_name)

        if result and result.latest_tag:
            response = f"""Found image for "{image_name}":

**Image:** {result.repository}
**Registry:** {result.registry}
**Latest version:** {result.latest_stable or result.latest_tag}
**Full reference:** `{result.full_reference}`

Recent versions:
{chr(10).join(f'- {tag}' for tag in result.all_semver_tags[:5])}

Use this in your Dockerfile or Kubernetes manifest:
```
image: {result.full_reference}
```"""
        else:
            response = f"""Could not find image "{image_name}".

Try using `search_images` to find available images, or provide the full image path
(e.g., 'linuxserver/radarr' instead of just 'radarr')."""

        return [TextContent(type="text", text=response)]

    else:
        return [TextContent(type="text", text=f"Unknown tool: {name}")]


async def run_server():
    """Run the MCP server."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


def main():
    """Entry point for the MCP server."""
    asyncio.run(run_server())


if __name__ == "__main__":
    main()


