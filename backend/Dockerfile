FROM python:3.12-slim AS builder

WORKDIR /app
COPY pyproject.toml .
COPY app ./app
RUN python -m venv --without-pip /venv
RUN pip --python /venv/bin/python install --no-cache-dir .

FROM python:3.12-slim

WORKDIR /app
ENV PATH="/venv/bin:$PATH"
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV APP_ENV=production
RUN groupadd --system app && useradd --system --gid app --home-dir /app app
COPY --from=builder --chown=app:app /venv /venv
COPY --chown=app:app app ./app
COPY --chown=app:app alembic ./alembic
COPY --chown=app:app alembic.ini .

EXPOSE 8000
USER app
CMD ["python", "-m", "app.entrypoint"]
