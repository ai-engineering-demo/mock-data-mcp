FROM python:3.14-slim

# Unbuffered output so `docker logs` shows lines immediately; no .pyc on the read-only filesystem.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd --uid 10001 --no-create-home appuser

# Copy only what runs: tests/, scripts/ and docs/ never enter the image (G6).
COPY app/ app/
COPY data/seed/ data/seed/

USER appuser

# Exec form: Python is PID 1 and receives SIGTERM from `docker stop`.
CMD ["python", "-m", "app.main"]
