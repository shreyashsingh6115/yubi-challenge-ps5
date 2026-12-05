# Base image pinned by exact version and digest. The runtime has no third-party packages.
ARG PYTHON_IMAGE=python:3.13.7-slim-bookworm@sha256:adafcc17694d715c905b4c7bebd96907a1fd5cf183395f0ebc4d3428bd22d92d

FROM ${PYTHON_IMAGE} AS base
WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY src ./src
COPY data ./data

# docker build --target test .
FROM base AS test
COPY requirements-dev.lock pyproject.toml ./
RUN python -m pip install --no-cache-dir --require-hashes -r requirements-dev.lock
COPY tests ./tests
RUN python -m pytest -q -p no:cacheprovider

# docker build -t yubi-pms . && docker run --rm yubi-pms
FROM base AS runtime
RUN mkdir /out && chown 65534:65534 /out
USER 65534:65534
CMD ["python", "-m", "pms", "run", "--data", "data/sample", "--out", "/out"]
