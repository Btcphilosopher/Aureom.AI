# API, migrations, seed and worker share this image. Build context: the POLSKI-FREIGHT folder.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt
COPY alembic.ini ./
COPY backend backend
COPY database database
COPY services/__init__.py services/__init__.py
COPY services/notification_engine services/notification_engine
RUN useradd --uid 10001 --no-create-home freight && mkdir -p /data/documents && chown freight /data/documents
USER freight
EXPOSE 8000
# One process per container keeps the Prometheus counters whole; scale with more containers.
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
