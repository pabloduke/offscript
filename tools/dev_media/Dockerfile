FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv==0.13.17 \
    && uv pip install --system --no-cache pillow==13.0.0

WORKDIR /srv
COPY *.py ./tools/dev_media/
CMD ["python", "-m", "tools.dev_media", "--output-dir", "/output"]
