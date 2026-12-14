FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OPENBLAS_NUM_THREADS=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends sqlite3 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-datos.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-datos.txt && useradd --uid 10001 --create-home gool
COPY . .
USER gool
CMD ["waitress-serve", "--listen=0.0.0.0:8090", "--threads=4", "--no-clear-untrusted-proxy-headers", "app:app"]
