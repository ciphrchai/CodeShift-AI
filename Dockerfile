# Multi-stage Dockerfile for single-URL deployment (Render / Railway / Fly.io)
# Stage 1: Build React + Vite frontend
FROM node:22-slim AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python 3.12 runtime + FastAPI + built SPA + Node 22 binary (for JS/TS sandboxes)
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CODESHIFT_JOBS_DIR=/tmp/codeshift_jobs

WORKDIR /app

# Copy Node.js binary from Stage 1 so legacy_invoice_js & TypeScript sandboxes work in production
COPY --from=frontend-builder /usr/local/bin/node /usr/local/bin/node

# Install Python backend dependencies
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Copy backend, samples, eval, and built frontend dist
COPY backend/ ./backend/
COPY samples/ ./samples/
COPY eval/ ./eval/
COPY --from=frontend-builder /app/frontend/dist ./frontend/dist

RUN mkdir -p /tmp/codeshift_jobs

EXPOSE 8000

CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
