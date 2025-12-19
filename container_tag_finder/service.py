"""High-level service for querying image tags."""

import asyncio
import re

from .models import ImageInfo, LatestTagResponse, SearchResponse, SearchResult, TagQuery
from .registry import (
    DockerHubClient,
    GHCRClient,
    QuayClient,
    get_client_for_registry,
    parse_image_reference,
)
from .semver import (
    filter_tags_by_pattern,
    find_latest_for_major,
    find_latest_version,
    parse_version,
    sort_versions,
)


class ImageTagService:
    """Service for querying and analyzing container image tags."""

    async def get_tags(self, query: TagQuery) -> ImageInfo:
        """
        Get all tags for an image with semantic version analysis.

        Args:
            query: Tag query parameters

        Returns:
            ImageInfo with all tags and latest version info
        """
        registry, repository, _ = parse_image_reference(query.image)

        async with get_client_for_registry(registry) as client:
            info = await client.list_tags(repository, limit=query.limit)

        # Apply filter if provided
        if query.filter_pattern:
            pattern = re.compile(query.filter_pattern)
            info.tags = [t for t in info.tags if pattern.search(t.name)]

        # Find latest versions
        tag_names = [t.name for t in info.tags]

        latest = find_latest_version(
            tag_names, include_prerelease=query.include_prerelease
        )
        if latest:
            info.latest_semver = latest.original

        stable = find_latest_version(tag_names, include_prerelease=False)
        if stable:
            info.latest_stable = stable.original

        return info

    async def get_latest(
        self,
        image: str,
        include_prerelease: bool = False,
        major_version: int | None = None,
        filter_pattern: str | None = None,
    ) -> LatestTagResponse:
        """
        Get the latest tag for an image.

        This is the primary method for agents - it returns the single latest
        tag that matches the criteria.

        Args:
            image: Image reference (e.g., 'nginx', 'ghcr.io/owner/repo')
            include_prerelease: Include prerelease versions
            major_version: Only consider tags with this major version
            filter_pattern: Regex pattern to filter tags

        Returns:
            LatestTagResponse with the latest matching tag
        """
        registry, repository, _ = parse_image_reference(image)

        async with get_client_for_registry(registry) as client:
            info = await client.list_tags(repository, limit=200)

        tag_names = [t.name for t in info.tags]

        # Apply pattern filter if provided
        if filter_pattern:
            tag_names = filter_tags_by_pattern(tag_names, filter_pattern)

        # Find latest version based on criteria
        if major_version is not None:
            latest = find_latest_for_major(tag_names, major_version)
        else:
            latest = find_latest_version(
                tag_names, include_prerelease=include_prerelease
            )

        # Also find latest stable for comparison
        stable = find_latest_version(tag_names, include_prerelease=False)

        # Get all semver tags sorted
        sorted_versions = sort_versions(tag_names, include_prerelease=True)
        all_semver = [v.original for v in sorted_versions[:20]]

        latest_tag = latest.original if latest else None
        latest_stable_tag = stable.original if stable else None

        # Build full reference
        full_ref = None
        if latest_tag:
            if registry == "docker.io":
                # Use short form for Docker Hub
                if repository.startswith("library/"):
                    full_ref = f"{repository[8:]}:{latest_tag}"
                else:
                    full_ref = f"{repository}:{latest_tag}"
            else:
                full_ref = f"{registry}/{repository}:{latest_tag}"

        # Try to get digest for the latest tag
        digest = None
        if latest_tag:
            for t in info.tags:
                if t.name == latest_tag and t.digest:
                    digest = t.digest
                    break

        return LatestTagResponse(
            image=image,
            registry=registry,
            repository=repository,
            latest_tag=latest_tag,
            latest_stable=latest_stable_tag,
            full_reference=full_ref,
            digest=digest,
            all_semver_tags=all_semver,
        )

    async def compare_versions(
        self, image: str, current_tag: str
    ) -> dict:
        """
        Compare a current tag to the latest available.

        Useful for checking if an update is available.

        Args:
            image: Image reference
            current_tag: The tag currently in use

        Returns:
            Dict with comparison info
        """
        registry, repository, _ = parse_image_reference(image)

        async with get_client_for_registry(registry) as client:
            info = await client.list_tags(repository, limit=200)

        tag_names = [t.name for t in info.tags]
        current = parse_version(current_tag)
        latest = find_latest_version(tag_names, include_prerelease=False)

        if current is None:
            return {
                "current_tag": current_tag,
                "current_is_semver": False,
                "latest_tag": latest.original if latest else None,
                "update_available": None,
                "message": f"Current tag '{current_tag}' is not a semantic version",
            }

        if latest is None:
            return {
                "current_tag": current_tag,
                "current_is_semver": True,
                "latest_tag": None,
                "update_available": None,
                "message": "No semantic version tags found",
            }

        update_available = latest > current
        update_type = None
        if update_available:
            if latest.major > current.major:
                update_type = "major"
            elif latest.minor > current.minor:
                update_type = "minor"
            else:
                update_type = "patch"

        return {
            "current_tag": current_tag,
            "current_version": f"{current.major}.{current.minor}.{current.patch}",
            "current_is_semver": True,
            "latest_tag": latest.original,
            "latest_version": f"{latest.major}.{latest.minor}.{latest.patch}",
            "update_available": update_available,
            "update_type": update_type,
            "message": (
                f"Update available: {current.original} → {latest.original}"
                if update_available
                else "Already on latest version"
            ),
        }

    async def search_images(self, query: str, limit: int = 10) -> SearchResponse:
        """
        Search for images across registries.

        Currently searches Docker Hub. Future: add GHCR, Quay search.

        Args:
            query: Search query (e.g., 'radarr', 'redis')
            limit: Max results to return

        Returns:
            SearchResponse with matching images
        """
        results: list[SearchResult] = []
        registries_searched = []

        # Search Docker Hub
        async with DockerHubClient() as client:
            hub_results = await client.search(query, limit=limit)
            results.extend(hub_results)
            registries_searched.append("docker.io")

        # Sort by stars/pulls to get most popular first
        results.sort(key=lambda r: (r.stars or 0), reverse=True)

        return SearchResponse(
            query=query,
            results=results[:limit],
            registries_searched=registries_searched,
        )

    async def find_image(
        self,
        name: str,
        check_registries: list[str] | None = None,
    ) -> LatestTagResponse | None:
        """
        Find an image by name, trying multiple registries and common namespaces.

        This is the "smart" lookup that agents should use when they're not sure
        where an image lives.

        Args:
            name: Image name (e.g., 'radarr', 'nginx', 'prometheus')
            check_registries: Registries to check (default: docker.io, ghcr.io, quay.io)

        Returns:
            LatestTagResponse if found, None otherwise
        """
        if check_registries is None:
            check_registries = ["docker.io", "ghcr.io", "quay.io"]

        # If name already has a registry prefix, just look it up directly
        if "/" in name and ("." in name.split("/")[0] or ":" in name.split("/")[0]):
            try:
                return await self.get_latest(name)
            except Exception:
                return None

        # If name has a slash (e.g., "autobrr/qui"), try it on multiple registries
        if "/" in name:
            # Try this exact path on Docker Hub, GHCR, and Quay
            for registry in check_registries:
                try:
                    if registry == "docker.io":
                        result = await self.get_latest(name)
                    else:
                        result = await self.get_latest(f"{registry}/{name}")
                    if result.latest_tag:
                        return result
                except Exception:
                    continue

        # Common namespace patterns to try for each registry
        # Order matters - more specific/popular first
        docker_hub_patterns = [
            name,  # Official image (library/name)
            f"linuxserver/{name}",  # Popular for media apps
            f"bitnami/{name}",  # Popular for databases/apps
            f"library/{name}",  # Explicit official
        ]

        ghcr_patterns = [
            f"{name}/{name}",  # Common pattern: org/repo where org == repo name
            f"linuxserver/{name}",  # linuxserver also publishes to GHCR
        ]

        quay_patterns = [
            f"prometheus/{name}",  # Prometheus ecosystem
            f"{name}/{name}",  # Similar pattern as GHCR
        ]

        async def try_registry(registry: str, patterns: list[str]) -> LatestTagResponse | None:
            """Try to find image in a registry with various patterns."""
            for pattern in patterns:
                try:
                    if registry == "docker.io":
                        image_ref = pattern
                    else:
                        image_ref = f"{registry}/{pattern}"
                    result = await self.get_latest(image_ref)
                    if result.latest_tag:
                        return result
                except Exception:
                    continue
            return None

        # Try registries in parallel
        tasks = []
        if "docker.io" in check_registries:
            tasks.append(try_registry("docker.io", docker_hub_patterns))
        if "ghcr.io" in check_registries:
            tasks.append(try_registry("ghcr.io", ghcr_patterns))
        if "quay.io" in check_registries:
            tasks.append(try_registry("quay.io", quay_patterns))

        if not tasks:
            return None

        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Return first successful result
        for result in results:
            if isinstance(result, LatestTagResponse) and result.latest_tag:
                return result

        # If direct lookup failed, try searching Docker Hub
        search_results = await self.search_images(name, limit=5)
        if search_results.results:
            # Try the top result
            top_result = search_results.results[0]
            try:
                return await self.get_latest(top_result.name)
            except Exception:
                pass

        return None


# Singleton instance for convenience
_service: ImageTagService | None = None


def get_service() -> ImageTagService:
    """Get the singleton ImageTagService instance."""
    global _service
    if _service is None:
        _service = ImageTagService()
    return _service


