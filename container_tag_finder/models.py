"""Data models for the Image Tag API."""

from datetime import datetime
from enum import Enum
from typing import Annotated

from pydantic import BaseModel, Field


class Registry(str, Enum):
    """Supported container registries."""

    DOCKER_HUB = "docker.io"
    GHCR = "ghcr.io"
    QUAY = "quay.io"
    GCR = "gcr.io"
    ECR_PUBLIC = "public.ecr.aws"


class ImageTag(BaseModel):
    """Represents a single image tag."""

    name: str = Field(description="The tag name (e.g., 'v1.2.3', 'latest')")
    digest: str | None = Field(default=None, description="The image digest (sha256:...)")
    created_at: datetime | None = Field(default=None, description="When this tag was pushed")
    size_bytes: int | None = Field(default=None, description="Compressed image size in bytes")
    is_semver: bool = Field(default=False, description="Whether this tag follows semantic versioning")


class SemVerTag(BaseModel):
    """A tag parsed as a semantic version."""

    tag: str = Field(description="Original tag string")
    major: int
    minor: int
    patch: int
    prerelease: str | None = Field(default=None, description="Prerelease identifier (e.g., 'rc1', 'beta')")
    build: str | None = Field(default=None, description="Build metadata")

    @property
    def is_stable(self) -> bool:
        """Returns True if this is a stable release (no prerelease)."""
        return self.prerelease is None

    def __lt__(self, other: "SemVerTag") -> bool:
        if (self.major, self.minor, self.patch) != (other.major, other.minor, other.patch):
            return (self.major, self.minor, self.patch) < (other.major, other.minor, other.patch)
        # Prerelease versions have lower precedence than stable
        if self.prerelease is None and other.prerelease is not None:
            return False
        if self.prerelease is not None and other.prerelease is None:
            return True
        return (self.prerelease or "") < (other.prerelease or "")


class ImageInfo(BaseModel):
    """Complete information about an image's tags."""

    registry: str = Field(description="The registry hosting this image")
    repository: str = Field(description="Full repository path (e.g., 'library/nginx', 'bitnami/redis')")
    tags: list[ImageTag] = Field(default_factory=list, description="All available tags")
    latest_semver: str | None = Field(default=None, description="The latest semantic version tag")
    latest_stable: str | None = Field(default=None, description="The latest stable (non-prerelease) semantic version")


class TagQuery(BaseModel):
    """Request to query image tags."""

    image: Annotated[str, Field(description="Image reference (e.g., 'nginx', 'ghcr.io/owner/repo', 'bitnami/redis')")]
    filter_pattern: str | None = Field(
        default=None,
        description="Regex pattern to filter tags (e.g., '^v3\\.', '^[0-9]+\\.[0-9]+\\.[0-9]+$')"
    )
    include_prerelease: bool = Field(default=False, description="Include prerelease versions in latest calculation")
    limit: int = Field(default=50, ge=1, le=500, description="Maximum number of tags to return")


class LatestTagResponse(BaseModel):
    """Response with the latest tag information."""

    image: str = Field(description="The queried image reference")
    registry: str = Field(description="The resolved registry")
    repository: str = Field(description="The resolved repository path")
    latest_tag: str | None = Field(description="The latest tag matching criteria")
    latest_stable: str | None = Field(description="The latest stable semantic version")
    full_reference: str | None = Field(description="Full image reference with tag (e.g., 'nginx:1.27.3')")
    digest: str | None = Field(description="Digest of the latest tag")
    all_semver_tags: list[str] = Field(
        default_factory=list,
        description="All semantic version tags, sorted newest first"
    )


class SearchResult(BaseModel):
    """A single image search result."""

    name: str = Field(description="Full image name (e.g., 'linuxserver/radarr')")
    registry: str = Field(description="Registry where the image was found")
    description: str | None = Field(default=None, description="Image description")
    stars: int | None = Field(default=None, description="Star count (Docker Hub)")
    official: bool = Field(default=False, description="Whether this is an official image")
    pulls: int | None = Field(default=None, description="Pull count")


class SearchResponse(BaseModel):
    """Response from image search."""

    query: str = Field(description="The search query")
    results: list[SearchResult] = Field(default_factory=list, description="Matching images")
    registries_searched: list[str] = Field(default_factory=list, description="Registries that were searched")


