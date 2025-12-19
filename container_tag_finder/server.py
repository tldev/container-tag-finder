"""FastAPI server for the Container Tag Finder."""

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from .models import ImageInfo, LatestTagResponse, SearchResponse, TagQuery
from .service import get_service

app = FastAPI(
    title="Container Tag Finder",
    description="""
Query container image tags from various registries.

## Features
- Query tags from Docker Hub, ghcr.io, quay.io, and other OCI registries
- Semantic version parsing to find the *actual* latest version
- Filter tags by pattern
- Compare current versions to latest

## For AI Agents
The `/latest/{image}` endpoint is designed for AI agents that need to find
the latest version of a container image without using the ambiguous "latest" tag.

Example: `GET /latest/nginx` returns `nginx:1.27.3` (or whatever the latest stable is)
""",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class HealthResponse(BaseModel):
    status: str
    version: str


@app.get("/health", response_model=HealthResponse)
async def health():
    """Health check endpoint."""
    return HealthResponse(status="ok", version="0.1.0")


@app.get("/latest/{image:path}", response_model=LatestTagResponse)
async def get_latest_tag(
    image: str,
    include_prerelease: bool = Query(
        default=False,
        description="Include prerelease/RC versions when finding latest"
    ),
    major: int | None = Query(
        default=None,
        description="Only consider tags with this major version (e.g., 3 for v3.x.x)"
    ),
    pattern: str | None = Query(
        default=None,
        description="Regex pattern to filter tags (e.g., '^v3\\.' or '^[0-9]+\\.[0-9]+$')"
    ),
):
    """
    Get the latest tag for a container image.

    This is the primary endpoint for AI agents. It returns the latest
    semantic version tag, not the ambiguous "latest" tag.

    **Examples:**
    - `GET /latest/nginx` → Returns latest nginx version
    - `GET /latest/bitnami/redis` → Returns latest bitnami/redis version
    - `GET /latest/ghcr.io/kedacore/keda` → Returns latest KEDA version
    - `GET /latest/nginx?major=1` → Returns latest nginx 1.x version

    **Image formats supported:**
    - `nginx` (Docker Hub official image)
    - `bitnami/redis` (Docker Hub user/org image)
    - `ghcr.io/owner/repo` (GitHub Container Registry)
    - `quay.io/prometheus/prometheus` (Quay.io)
    - `gcr.io/project/image` (Google Container Registry)
    """
    try:
        service = get_service()
        return await service.get_latest(
            image=image,
            include_prerelease=include_prerelease,
            major_version=major,
            filter_pattern=pattern,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/tags", response_model=ImageInfo)
async def list_tags(query: TagQuery):
    """
    List all tags for an image with optional filtering.

    Returns all available tags along with semantic version analysis.
    """
    try:
        service = get_service()
        return await service.get_tags(query)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/tags/{image:path}", response_model=ImageInfo)
async def get_tags(
    image: str,
    pattern: str | None = Query(default=None, description="Regex pattern to filter tags"),
    include_prerelease: bool = Query(default=True, description="Include prerelease versions"),
    limit: int = Query(default=50, ge=1, le=500, description="Maximum tags to return"),
):
    """
    List tags for an image via GET request.

    Simpler alternative to POST /tags for basic queries.
    """
    try:
        service = get_service()
        query = TagQuery(
            image=image,
            filter_pattern=pattern,
            include_prerelease=include_prerelease,
            limit=limit,
        )
        return await service.get_tags(query)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


class CompareResponse(BaseModel):
    current_tag: str
    current_is_semver: bool
    current_version: str | None = None
    latest_tag: str | None
    latest_version: str | None = None
    update_available: bool | None
    update_type: str | None = None
    message: str


@app.get("/compare/{image:path}", response_model=CompareResponse)
async def compare_version(
    image: str,
    current: str = Query(..., description="The current tag to compare"),
):
    """
    Compare a current tag to the latest available version.

    Useful for checking if an update is available.

    **Example:** `GET /compare/nginx?current=1.25.0`
    """
    try:
        service = get_service()
        result = await service.compare_versions(image, current)
        return CompareResponse(**result)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/search", response_model=SearchResponse)
async def search_images(
    q: str = Query(..., description="Search query (e.g., 'radarr', 'redis')"),
    limit: int = Query(default=10, ge=1, le=50, description="Max results"),
):
    """
    Search for images across registries.

    Searches Docker Hub for images matching the query.

    **Example:** `GET /search?q=radarr`
    """
    try:
        service = get_service()
        return await service.search_images(q, limit=limit)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/find/{name:path}", response_model=LatestTagResponse)
async def find_image(
    name: str,
):
    """
    Find an image by name, searching across registries and common namespaces.

    This is the "smart" endpoint - if you're not sure where an image lives,
    use this. It will:
    1. Try common namespaces (linuxserver/, bitnami/, etc.)
    2. Search Docker Hub if direct lookup fails
    3. Return the best match with latest version info

    **Examples:**
    - `GET /find/radarr` → Finds linuxserver/radarr
    - `GET /find/redis` → Finds official redis or bitnami/redis
    - `GET /find/prometheus` → Finds quay.io/prometheus/prometheus
    """
    try:
        service = get_service()
        result = await service.find_image(name)
        if result is None:
            raise HTTPException(
                status_code=404,
                detail=f"Could not find image '{name}' in any registry"
            )
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def main():
    """Run the API server."""
    import os

    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8080"))
    reload = os.getenv("RELOAD", "false").lower() == "true"

    uvicorn.run(
        "container_tag_finder.server:app",
        host=host,
        port=port,
        reload=reload,
    )


if __name__ == "__main__":
    main()

