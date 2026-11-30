# Webhook bot image (built by GitHub Actions, run on Azure Container Apps). Settings come from
# the app's environment and secrets; .env never goes into the image (see .dockerignore).
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# STATE_FILE: the platform may run the container as another user; /tmp is always writable
# (the state is lost on restart there anyway).
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    STATE_FILE=/tmp/state.sqlite \
    HOST=0.0.0.0 \
    PORT=8000

EXPOSE 8000

RUN useradd --create-home bot
WORKDIR /app

COPY pyproject.toml ./
COPY app ./app
COPY data ./data
# Editable: the catalog is found relative to the source tree.
RUN pip install -e ".[demo]" && chown -R bot /app

USER bot
CMD ["python", "-m", "app.main"]
