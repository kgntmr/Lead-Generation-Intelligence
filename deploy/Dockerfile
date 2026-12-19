# R06: Alpine base. The Debian 13 slim base carried 86 HIGH/CRITICAL findings
# with no upstream fix (util-linux, gnupg, libxml2, tesseract, expat, sqlite...),
# which the fail-closed image gate correctly rejects. Same Python 3.11 line,
# same constraints, same OCR/seccomp capabilities; the gate is unchanged.
FROM python:3.11-alpine@sha256:da9a76d02c65b0c36a747267b4fb1947b7809e36fb777451979671f624980db2
WORKDIR /app
# Install available Alpine security updates before adding document tools.
RUN apk upgrade --no-cache && apk add --no-cache libseccomp poppler-utils tesseract-ocr tesseract-ocr-data-eng
COPY pyproject.toml README.md ./
COPY requirements/constraints-py311.txt ./requirements/constraints-py311.txt
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
COPY deploy/roles.sql deploy/provision_roles.py deploy/provision_sales.py ./deploy/
# Build-only setuptools vendors vulnerable wheel and jaraco.context; do not retain
# these build tools in the deployed runtime. Fail if any dependency requires them.
# The base image bundles pip 24.0 (six fixed advisories): build with a fixed
# release, then remove pip too. The runtime needs no package manager, and pip's
# vendored pkg_resources is reported as setuptools 70.3.0 via its embedded SBOM.
RUN pip install --no-cache-dir 'pip==26.3.1' \
    && pip install --no-cache-dir -c requirements/constraints-py311.txt '.[postgres,web]' \
    && pip uninstall -y setuptools wheel \
    && pip check \
    && python -m pip uninstall -y pip \
    && adduser -S -D -H -u 10001 appuser
USER 10001
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "lead_engine.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
