# Stage 1: build the frontend so the API can serve it on the same origin.
FROM node:20-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install
COPY frontend/ ./
RUN npm run build

# Stage 2: API serving UI + API from one link (http://localhost:8000).
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt psycopg2-binary==2.9.10

COPY backend/ backend/
COPY scripts/ scripts/
COPY --from=frontend /build/dist frontend/dist

ENV ANATO3D_STORAGE_ROOT=/data/storage \
    ANATO3D_DATABASE_URL=sqlite:////data/storage/anato3d.db

EXPOSE 8000
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
