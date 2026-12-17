FROM python:3.13-slim
WORKDIR /srv
RUN pip install --no-cache-dir uv==0.13.17
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-cache
COPY app ./app
USER nobody
CMD [".venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
