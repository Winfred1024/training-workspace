FROM node:22-bookworm-slim AS web
WORKDIR /src
COPY web/package*.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server server
COPY migrations migrations
COPY alembic.ini AGENTS.md ./
COPY docs docs
COPY exporters/lab_export.pyz exporters/
COPY --from=web /src/dist web/dist
CMD ["python","-m","uvicorn","server.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
