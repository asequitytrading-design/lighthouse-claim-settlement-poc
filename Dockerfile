# Local run of the Lighthouse app (same entry point as the Databricks App: apps/lighthouse_demo/serve.py).
# Build:  docker compose build lighthouse-app      Run:  docker compose up lighthouse-app
# Credentials and per-environment values arrive as environment variables from .env
# (python scripts/lh_env.py --env local render); nothing secret is baked into the image.
FROM node:22-slim AS ui
WORKDIR /ui
COPY apps/lighthouse_demo/web/package.json apps/lighthouse_demo/web/package-lock.json ./
RUN npm ci
COPY apps/lighthouse_demo/web/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
COPY requirements.txt ./
RUN pip install -r requirements.txt
COPY . .
COPY --from=ui /ui/dist apps/lighthouse_demo/web/dist
EXPOSE 8000
CMD ["python", "apps/lighthouse_demo/serve.py"]
