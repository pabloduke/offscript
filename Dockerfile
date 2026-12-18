FROM python:3.13-slim AS dependencies
WORKDIR /srv
RUN pip install --no-cache-dir uv==0.13.17
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache
FROM dependencies AS importer
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY app ./app
ENTRYPOINT [".venv/bin/python", "-m", "app.legacy"]

FROM dependencies AS web
COPY app ./app
USER nobody
CMD [".venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
