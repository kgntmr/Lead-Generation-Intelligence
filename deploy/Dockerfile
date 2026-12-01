FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY migrations ./migrations
COPY alembic.ini ./
COPY deploy/roles.sql deploy/provision_roles.py ./deploy/
RUN pip install --no-cache-dir '.[postgres,web]' && useradd --system --uid 10001 --create-home appuser
USER 10001
ENV PYTHONUNBUFFERED=1
EXPOSE 8000
CMD ["uvicorn", "lead_engine.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
