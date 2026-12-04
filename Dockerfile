# Multi-stage production build: serves both built React frontend and FastAPI backend from one URL.
FROM node:22-slim AS frontend-builder
WORKDIR /app/frontend

COPY frontend/package.json frontend/package-lock.json ./
COPY frontend/scripts ./scripts
RUN npm ci

COPY frontend/ ./
# Ensure MediaPipe WASM & 4 MB face model are bundled inside dist/ so visitors don't depend on Google CDN.
RUN node scripts/copy-mediapipe.mjs && (npm run fetch-model || true) && npm run build

FROM python:3.12-slim AS runtime
WORKDIR /app/backend

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8765 \
    ENGINE=minimax \
    EXTRA_ENGINES=gemini \
    FRONTEND_DIST=/app/frontend/dist

COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY backend/run.py ./run.py
COPY --from=frontend-builder /app/frontend/dist /app/frontend/dist

EXPOSE 8765

CMD ["python", "run.py"]
