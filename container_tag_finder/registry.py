"""Registry client for querying container image tags."""

import re
from abc import ABC, abstractmethod
from datetime import datetime

import httpx

from .models import ImageInfo, ImageTag, Registry, SearchResult


class RegistryClient(ABC):
    """Abstract base class for registry clients."""

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(timeout=self.timeout)
        return self

    async def __aexit__(self, *args):
        if self._client:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("Client not initialized. Use async context manager.")
        return self._client

    @abstractmethod
    async def list_tags(self, repository: str, limit: int = 50) -> ImageInfo:
        """List tags for a repository."""
        ...

    @abstractmethod
    async def get_tag_details(self, repository: str, tag: str) -> ImageTag | None:
        """Get details for a specific tag."""
        ...


class DockerHubClient(RegistryClient):
    """Client for Docker Hub (docker.io)."""

    BASE_URL = "https://hub.docker.com/v2"
    AUTH_URL = "https://auth.docker.io/token"
    REGISTRY_URL = "https://registry-1.docker.io/v2"

    def _normalize_repository(self, repository: str) -> str:
        """Normalize repository name (add 'library/' for official images)."""
        if "/" not in repository:
            return f"library/{repository}"
        return repository

    async def _get_auth_token(self, repository: str) -> str:
        """Get authentication token for Docker Hub registry API."""
        params = {
            "service": "registry.docker.io",
            "scope": f"repository:{repository}:pull",
        }
        response = await self.client.get(self.AUTH_URL, params=params)
        response.raise_for_status()
        return response.json()["token"]

    def _parse_link_header(self, link_header: str) -> str | None:
        """Parse the Link header to extract the next page URL."""
        # Format: </v2/.../tags/list?n=...&last=...>; rel="next"
        if not link_header:
            return None
        
        for part in link_header.split(","):
            if 'rel="next"' in part or "rel=next" in part:
                # Extract URL between < and >
                start = part.find("<")
                end = part.find(">")
                if start != -1 and end != -1:
                    return part[start + 1:end]
        return None

    async def list_tags(self, repository: str, limit: int = 50, max_pages: int = 20) -> ImageInfo:
        """List tags from Docker Hub using the registry API with pagination.
        
        Args:
            repository: Repository name
            limit: Target number of tags to retrieve (soft limit)
            max_pages: Maximum number of pages to fetch to prevent infinite loops
        """
        repo = self._normalize_repository(repository)

        # Use the registry API to get ALL tag names (more complete than Hub API)
        token = await self._get_auth_token(repo)
        headers = {"Authorization": f"Bearer {token}"}
        
        all_tag_names: list[str] = []
        url: str | None = f"{self.REGISTRY_URL}/{repo}/tags/list"
        pages_fetched = 0
        
        while url and pages_fetched < max_pages:
            response = await self.client.get(url, headers=headers)

            # Docker Hub returns 401 for non-existent repos (not 404)
            if response.status_code == 401:
                raise ValueError(
                    f"Image '{repo}' not found on Docker Hub. "
                    "Check the image name or ensure it's a public repository."
                )
            if response.status_code == 404:
                raise ValueError(f"Image '{repo}' not found on Docker Hub.")

            response.raise_for_status()
            data = response.json()

            page_tags = data.get("tags", [])
            all_tag_names.extend(page_tags)
            pages_fetched += 1
            
            # Check for next page via Link header
            link_header = response.headers.get("Link", "")
            next_path = self._parse_link_header(link_header)
            
            if next_path:
                # next_path is relative like /v2/.../tags/list?...
                # Build full URL
                url = f"https://registry-1.docker.io{next_path}"
            else:
                url = None

        # Create ImageTag objects for all tags
        tags = [
            ImageTag(name=tag_name, is_semver=self._is_semver(tag_name))
            for tag_name in all_tag_names
        ]

        return ImageInfo(
            registry=Registry.DOCKER_HUB.value,
            repository=repo,
            tags=tags,
        )

    async def get_tag_details(self, repository: str, tag: str) -> ImageTag | None:
        """Get details for a specific tag."""
        repo = self._normalize_repository(repository)
        url = f"{self.BASE_URL}/repositories/{repo}/tags/{tag}"

        try:
            response = await self.client.get(url)
            if response.status_code == 200:
                item = response.json()
                created = None
                if item.get("last_updated"):
                    try:
                        created = datetime.fromisoformat(
                            item["last_updated"].replace("Z", "+00:00")
                        )
                    except (ValueError, TypeError):
                        pass

                digest = None
                if item.get("images") and len(item["images"]) > 0:
                    digest = item["images"][0].get("digest")

                return ImageTag(
                    name=item["name"],
                    digest=digest,
                    created_at=created,
                    size_bytes=item.get("full_size"),
                    is_semver=self._is_semver(item["name"]),
                )
        except httpx.HTTPError:
            pass

        return None

    @staticmethod
    def _is_semver(tag: str) -> bool:
        """Check if a tag looks like a semantic version."""
        # Match patterns like: 1.2.3, v1.2.3, 1.2.3-rc1, 1.2.3-alpine, etc.
        pattern = r"^v?(\d+)\.(\d+)\.(\d+)(-[a-zA-Z0-9._-]+)?(\+[a-zA-Z0-9._-]+)?$"
        return bool(re.match(pattern, tag))

    async def search(self, query: str, limit: int = 10) -> list[SearchResult]:
        """Search for images on Docker Hub."""
        url = f"{self.BASE_URL}/search/repositories"
        params = {"query": query, "page_size": min(limit, 100)}

        try:
            response = await self.client.get(url, params=params)
            response.raise_for_status()
            data = response.json()

            results = []
            for item in data.get("results", [])[:limit]:
                name = item.get("repo_name", item.get("name", ""))
                results.append(
                    SearchResult(
                        name=name,
                        registry="docker.io",
                        description=item.get("short_description") or item.get("description"),
                        stars=item.get("star_count"),
                        official=item.get("is_official", False),
                        pulls=item.get("pull_count"),
                    )
                )
            return results
        except httpx.HTTPError:
            return []


class GHCRClient(RegistryClient):
    """Client for GitHub Container Registry (ghcr.io)."""

    REGISTRY_URL = "https://ghcr.io/v2"
    TOKEN_URL = "https://ghcr.io/token"

    async def _get_auth_token(self, repository: str) -> str:
        """Get anonymous auth token for GHCR."""
        params = {
            "service": "ghcr.io",
            "scope": f"repository:{repository}:pull",
        }
        response = await self.client.get(self.TOKEN_URL, params=params)
        response.raise_for_status()
        return response.json()["token"]

    def _parse_link_header(self, link_header: str) -> str | None:
        """Parse the Link header to extract the next page URL."""
        if not link_header:
            return None
        
        for part in link_header.split(","):
            if 'rel="next"' in part or "rel=next" in part:
                start = part.find("<")
                end = part.find(">")
                if start != -1 and end != -1:
                    return part[start + 1:end]
        return None

    async def list_tags(self, repository: str, limit: int = 50, max_pages: int = 20) -> ImageInfo:
        """List tags from GHCR with pagination support."""
        token = await self._get_auth_token(repository)
        headers = {"Authorization": f"Bearer {token}"}

        all_tag_names: list[str] = []
        url: str | None = f"{self.REGISTRY_URL}/{repository}/tags/list"
        pages_fetched = 0

        while url and pages_fetched < max_pages:
            response = await self.client.get(url, headers=headers)
            response.raise_for_status()
            data = response.json()

            page_tags = data.get("tags", [])
            all_tag_names.extend(page_tags)
            pages_fetched += 1

            # Check for next page via Link header
            link_header = response.headers.get("Link", "")
            next_path = self._parse_link_header(link_header)
            
            if next_path:
                url = f"https://ghcr.io{next_path}"
            else:
                url = None

        tags = [
            ImageTag(name=tag_name, is_semver=DockerHubClient._is_semver(tag_name))
            for tag_name in all_tag_names
        ]

        return ImageInfo(
            registry=Registry.GHCR.value,
            repository=repository,
            tags=tags,
        )

    async def get_tag_details(self, repository: str, tag: str) -> ImageTag | None:
        """Get details for a specific tag including digest."""
        try:
            token = await self._get_auth_token(repository)
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json",
            }
            url = f"{self.REGISTRY_URL}/{repository}/manifests/{tag}"
            response = await self.client.head(url, headers=headers)

            if response.status_code == 200:
                digest = response.headers.get("docker-content-digest")
                return ImageTag(
                    name=tag,
                    digest=digest,
                    is_semver=DockerHubClient._is_semver(tag),
                )
        except httpx.HTTPError:
            pass

        return None


class QuayClient(RegistryClient):
    """Client for Quay.io registry."""

    API_URL = "https://quay.io/api/v1"

    async def list_tags(self, repository: str, limit: int = 50) -> ImageInfo:
        """List tags from Quay.io."""
        url = f"{self.API_URL}/repository/{repository}/tag/"
        params = {"limit": limit, "onlyActiveTags": "true"}

        response = await self.client.get(url, params=params)
        response.raise_for_status()
        data = response.json()

        tags = []
        for item in data.get("tags", []):
            created = None
            if item.get("start_ts"):
                try:
                    created = datetime.fromtimestamp(item["start_ts"])
                except (ValueError, TypeError):
                    pass

            tags.append(
                ImageTag(
                    name=item["name"],
                    digest=item.get("manifest_digest"),
                    created_at=created,
                    size_bytes=item.get("size"),
                    is_semver=DockerHubClient._is_semver(item["name"]),
                )
            )

        return ImageInfo(
            registry=Registry.QUAY.value,
            repository=repository,
            tags=tags,
        )

    async def get_tag_details(self, repository: str, tag: str) -> ImageTag | None:
        """Get details for a specific tag."""
        url = f"{self.API_URL}/repository/{repository}/tag/"
        params = {"specificTag": tag}

        try:
            response = await self.client.get(url, params=params)
            if response.status_code == 200:
                data = response.json()
                tags = data.get("tags", [])
                if tags:
                    item = tags[0]
                    created = None
                    if item.get("start_ts"):
                        try:
                            created = datetime.fromtimestamp(item["start_ts"])
                        except (ValueError, TypeError):
                            pass

                    return ImageTag(
                        name=item["name"],
                        digest=item.get("manifest_digest"),
                        created_at=created,
                        size_bytes=item.get("size"),
                        is_semver=DockerHubClient._is_semver(item["name"]),
                    )
        except httpx.HTTPError:
            pass

        return None


class GenericOCIClient(RegistryClient):
    """Generic client for OCI-compliant registries."""

    def __init__(self, registry_host: str, timeout: float = 30.0):
        super().__init__(timeout)
        self.registry_host = registry_host
        self.base_url = f"https://{registry_host}/v2"

    async def _get_auth_token(self, repository: str, www_auth: str) -> str | None:
        """Parse WWW-Authenticate header and get token."""
        # Parse: Bearer realm="...",service="...",scope="..."
        match = re.search(r'realm="([^"]+)"', www_auth)
        if not match:
            return None

        realm = match.group(1)
        params = {}

        service_match = re.search(r'service="([^"]+)"', www_auth)
        if service_match:
            params["service"] = service_match.group(1)

        params["scope"] = f"repository:{repository}:pull"

        response = await self.client.get(realm, params=params)
        if response.status_code == 200:
            data = response.json()
            return data.get("token") or data.get("access_token")

        return None

    def _parse_link_header(self, link_header: str) -> str | None:
        """Parse the Link header to extract the next page URL."""
        if not link_header:
            return None
        
        for part in link_header.split(","):
            if 'rel="next"' in part or "rel=next" in part:
                start = part.find("<")
                end = part.find(">")
                if start != -1 and end != -1:
                    return part[start + 1:end]
        return None

    async def list_tags(self, repository: str, limit: int = 50, max_pages: int = 20) -> ImageInfo:
        """List tags using OCI distribution spec with pagination support."""
        url: str | None = f"{self.base_url}/{repository}/tags/list"
        headers: dict[str, str] = {}

        all_tag_names: list[str] = []
        pages_fetched = 0
        auth_token: str | None = None

        while url and pages_fetched < max_pages:
            response = await self.client.get(url, headers=headers)

            # Handle auth challenge (only on first request)
            if response.status_code == 401 and auth_token is None:
                www_auth = response.headers.get("www-authenticate", "")
                auth_token = await self._get_auth_token(repository, www_auth)
                if auth_token:
                    headers["Authorization"] = f"Bearer {auth_token}"
                    response = await self.client.get(url, headers=headers)

            response.raise_for_status()
            data = response.json()

            page_tags = data.get("tags", [])
            all_tag_names.extend(page_tags)
            pages_fetched += 1

            # Check for next page via Link header
            link_header = response.headers.get("Link", "")
            next_path = self._parse_link_header(link_header)
            
            if next_path:
                url = f"https://{self.registry_host}{next_path}"
            else:
                url = None

        tags = [
            ImageTag(name=tag_name, is_semver=DockerHubClient._is_semver(tag_name))
            for tag_name in all_tag_names
        ]

        return ImageInfo(
            registry=self.registry_host,
            repository=repository,
            tags=tags,
        )

    async def get_tag_details(self, repository: str, tag: str) -> ImageTag | None:
        """Get tag details via manifest HEAD request."""
        url = f"{self.base_url}/{repository}/manifests/{tag}"
        headers = {
            "Accept": "application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json"
        }

        response = await self.client.head(url, headers=headers)

        if response.status_code == 401:
            www_auth = response.headers.get("www-authenticate", "")
            token = await self._get_auth_token(repository, www_auth)
            if token:
                headers["Authorization"] = f"Bearer {token}"
                response = await self.client.head(url, headers=headers)

        if response.status_code == 200:
            digest = response.headers.get("docker-content-digest")
            return ImageTag(
                name=tag,
                digest=digest,
                is_semver=DockerHubClient._is_semver(tag),
            )

        return None


def get_client_for_registry(registry: str) -> RegistryClient:
    """Get the appropriate client for a registry."""
    registry = registry.lower()

    if registry in ("docker.io", "registry-1.docker.io", "index.docker.io", ""):
        return DockerHubClient()
    elif registry == "ghcr.io":
        return GHCRClient()
    elif registry == "quay.io":
        return QuayClient()
    else:
        return GenericOCIClient(registry)


def parse_image_reference(image: str) -> tuple[str, str, str | None]:
    """
    Parse an image reference into (registry, repository, tag).

    Examples:
        nginx -> (docker.io, library/nginx, None)
        nginx:1.27 -> (docker.io, library/nginx, 1.27)
        bitnami/redis -> (docker.io, bitnami/redis, None)
        ghcr.io/owner/repo:v1 -> (ghcr.io, owner/repo, v1)
        gcr.io/project/image -> (gcr.io, project/image, None)
    """
    tag = None

    # Handle digest references
    if "@" in image:
        image, _ = image.split("@", 1)

    # Extract tag if present
    if ":" in image:
        # Be careful: ghcr.io:443/owner/repo has a port, not a tag
        parts = image.rsplit(":", 1)
        # If the part after : contains /, it's likely a port or registry part
        if "/" not in parts[1]:
            image, tag = parts

    # Determine registry
    parts = image.split("/")

    # Check if first part looks like a registry (contains . or :)
    if len(parts) >= 2 and ("." in parts[0] or ":" in parts[0]):
        registry = parts[0]
        repository = "/".join(parts[1:])
    elif len(parts) == 1:
        # Official Docker Hub image
        registry = "docker.io"
        repository = f"library/{parts[0]}"
    else:
        # Docker Hub with namespace
        registry = "docker.io"
        repository = "/".join(parts)

    return registry, repository, tag

