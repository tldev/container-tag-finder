FROM python:3.12-slim AS builder

WORKDIR /app

# Install build dependencies
RUN pip install --no-cache-dir hatchling

# Copy project files
COPY pyproject.toml README.md ./
COPY container_tag_finder ./container_tag_finder/

# Build wheel
RUN pip wheel --no-deps --wheel-dir /wheels .

FROM python:3.12-slim

WORKDIR /app

# Copy wheel from builder
COPY --from=builder /wheels/*.whl /wheels/

# Install the package
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels

# Create non-root user
RUN useradd --create-home --shell /bin/bash appuser
USER appuser

# Default to running the API server
CMD ["container-tag-finder"]






