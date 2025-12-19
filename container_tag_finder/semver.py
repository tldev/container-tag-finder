"""Semantic version parsing and comparison utilities."""

import re
from dataclasses import dataclass
from functools import total_ordering


@total_ordering
@dataclass
class ParsedVersion:
    """A parsed semantic version."""

    original: str
    major: int
    minor: int
    patch: int
    prerelease: str | None = None
    build: str | None = None

    @property
    def is_stable(self) -> bool:
        """Returns True if this is a stable release (no prerelease identifier)."""
        return self.prerelease is None

    @property
    def version_tuple(self) -> tuple[int, int, int]:
        """Returns (major, minor, patch) tuple."""
        return (self.major, self.minor, self.patch)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ParsedVersion):
            return NotImplemented
        return (
            self.version_tuple == other.version_tuple
            and self.prerelease == other.prerelease
        )

    def __lt__(self, other: "ParsedVersion") -> bool:
        if self.version_tuple != other.version_tuple:
            return self.version_tuple < other.version_tuple

        # Both have same version, compare prerelease
        # No prerelease > with prerelease (stable is higher)
        if self.prerelease is None and other.prerelease is not None:
            return False
        if self.prerelease is not None and other.prerelease is None:
            return True
        if self.prerelease is None and other.prerelease is None:
            return False

        # Both have prerelease, compare them
        return self._compare_prerelease(self.prerelease, other.prerelease) < 0

    @staticmethod
    def _compare_prerelease(a: str | None, b: str | None) -> int:
        """Compare prerelease identifiers according to semver spec."""
        if a is None and b is None:
            return 0
        if a is None:
            return 1  # No prerelease > prerelease
        if b is None:
            return -1

        # Split by dots and compare each part
        parts_a = a.split(".")
        parts_b = b.split(".")

        for pa, pb in zip(parts_a, parts_b):
            # Numeric identifiers compared as integers
            a_is_num = pa.isdigit()
            b_is_num = pb.isdigit()

            if a_is_num and b_is_num:
                ia, ib = int(pa), int(pb)
                if ia != ib:
                    return ia - ib
            elif a_is_num:
                # Numeric < alphanumeric
                return -1
            elif b_is_num:
                return 1
            else:
                # Both alphanumeric, compare lexically
                if pa != pb:
                    return -1 if pa < pb else 1

        # All compared parts equal, longer one is greater
        return len(parts_a) - len(parts_b)

    def __hash__(self) -> int:
        return hash((self.version_tuple, self.prerelease))

    def __repr__(self) -> str:
        return f"ParsedVersion({self.original!r})"


# Patterns for different version formats commonly found in container images
VERSION_PATTERNS = [
    # Standard semver with optional v prefix: v1.2.3, 1.2.3
    re.compile(
        r"^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
        r"(?:-(?P<prerelease>[a-zA-Z0-9][a-zA-Z0-9.-]*))?"
        r"(?:\+(?P<build>[a-zA-Z0-9][a-zA-Z0-9.-]*))?$"
    ),
    # Two-part version: v1.2, 1.2 (treat as x.y.0)
    re.compile(
        r"^v?(?P<major>\d+)\.(?P<minor>\d+)"
        r"(?:-(?P<prerelease>[a-zA-Z0-9][a-zA-Z0-9.-]*))?$"
    ),
]

# Patterns to identify and skip non-version tags
SKIP_PATTERNS = [
    re.compile(r"^latest$", re.IGNORECASE),
    re.compile(r"^edge$", re.IGNORECASE),
    re.compile(r"^nightly", re.IGNORECASE),
    re.compile(r"^dev", re.IGNORECASE),
    re.compile(r"^master$", re.IGNORECASE),
    re.compile(r"^main$", re.IGNORECASE),
    re.compile(r"^sha-[a-f0-9]+$", re.IGNORECASE),  # Git SHA tags
]

# Common suffixes that indicate variants but shouldn't affect version comparison
# These will be stripped before version parsing
VARIANT_SUFFIXES = [
    "-alpine",
    "-slim",
    "-bullseye",
    "-bookworm",
    "-buster",
    "-jammy",
    "-focal",
    "-noble",
    "-perl",
    "-otp-",
    "-erlang-",
]


def parse_version(tag: str) -> ParsedVersion | None:
    """
    Parse a tag string into a ParsedVersion.

    Handles various formats:
    - Standard semver: 1.2.3, v1.2.3
    - With prerelease: 1.2.3-rc1, 1.2.3-beta.2
    - With build metadata: 1.2.3+build123
    - Two-part versions: 1.2, v1.2
    - Variants: 1.2.3-alpine (alpine becomes prerelease-like)

    Returns None if the tag doesn't look like a version.
    """
    # Skip obviously non-version tags
    for pattern in SKIP_PATTERNS:
        if pattern.match(tag):
            return None

    original_tag = tag
    variant_suffix = None

    # Check for variant suffixes
    tag_lower = tag.lower()
    for suffix in VARIANT_SUFFIXES:
        if suffix in tag_lower:
            idx = tag_lower.find(suffix)
            variant_suffix = tag[idx:]
            tag = tag[:idx]
            break

    # Try each pattern
    for pattern in VERSION_PATTERNS:
        match = pattern.match(tag)
        if match:
            groups = match.groupdict()
            major = int(groups["major"])
            minor = int(groups["minor"])
            patch = int(groups.get("patch") or 0)
            prerelease = groups.get("prerelease")
            build = groups.get("build")

            # If we stripped a variant suffix, incorporate it
            if variant_suffix:
                if prerelease:
                    prerelease = f"{prerelease}{variant_suffix}"
                else:
                    # Variant suffixes make a version "less than" base
                    prerelease = variant_suffix.lstrip("-")

            return ParsedVersion(
                original=original_tag,
                major=major,
                minor=minor,
                patch=patch,
                prerelease=prerelease,
                build=build,
            )

    return None


def find_latest_version(
    tags: list[str],
    include_prerelease: bool = False,
    major_filter: int | None = None,
    minor_filter: int | None = None,
) -> ParsedVersion | None:
    """
    Find the latest semantic version from a list of tags.

    Args:
        tags: List of tag strings
        include_prerelease: If True, include prerelease versions
        major_filter: If set, only consider versions with this major version
        minor_filter: If set (with major_filter), only consider this minor version

    Returns:
        The latest ParsedVersion, or None if no valid versions found.
    """
    versions: list[ParsedVersion] = []

    for tag in tags:
        version = parse_version(tag)
        if version is None:
            continue

        # Apply filters
        if major_filter is not None and version.major != major_filter:
            continue
        if minor_filter is not None and version.minor != minor_filter:
            continue

        # Skip prerelease if not wanted
        if not include_prerelease and not version.is_stable:
            continue

        versions.append(version)

    if not versions:
        return None

    return max(versions)


def find_latest_stable(tags: list[str]) -> ParsedVersion | None:
    """Find the latest stable (non-prerelease) version."""
    return find_latest_version(tags, include_prerelease=False)


def find_latest_for_major(tags: list[str], major: int) -> ParsedVersion | None:
    """Find the latest stable version for a specific major version."""
    return find_latest_version(tags, include_prerelease=False, major_filter=major)


def sort_versions(
    tags: list[str], include_prerelease: bool = True, descending: bool = True
) -> list[ParsedVersion]:
    """
    Sort tags by semantic version.

    Args:
        tags: List of tag strings
        include_prerelease: Include prerelease versions
        descending: Sort newest first if True

    Returns:
        List of ParsedVersion objects, sorted.
    """
    versions = []
    for tag in tags:
        version = parse_version(tag)
        if version is not None:
            if include_prerelease or version.is_stable:
                versions.append(version)

    return sorted(versions, reverse=descending)


def filter_tags_by_pattern(tags: list[str], pattern: str) -> list[str]:
    """
    Filter tags by a regex pattern.

    Args:
        tags: List of tag strings
        pattern: Regex pattern to match

    Returns:
        Tags matching the pattern.
    """
    regex = re.compile(pattern)
    return [tag for tag in tags if regex.search(tag)]





