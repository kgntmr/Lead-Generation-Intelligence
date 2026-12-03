FROM python:3.11-slim@sha256:7032841967d07aa3353905945dc186901c89b6b319c61425f4439f677a4a8a34
WORKDIR /app
# Install available Debian security updates before adding document tools.
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends libseccomp2 poppler-utils tesseract-ocr tesseract-ocr-eng && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md ./
COPY requirements/constraints-py311.txt ./requirements/constraints-py311.txt
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
COPY deploy/roles.sql deploy/provision_roles.py ./deploy/
# Build-only setuptools vendors vulnerable wheel and jaraco.context; do not retain
# these build tools in the deployed runtime. Fail if any dependency requires them.
RUN pip install --no-cache-dir -c requirements/constraints-py311.txt '.[postgres,web]' \
    && pip uninstall -y setuptools wheel \
    && pip check \
    && useradd --system --uid 10001 --create-home appuser
USER 10001
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "lead_engine.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
