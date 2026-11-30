FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DB_PATH=/data/bot.db

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY hlbot ./hlbot

# Data dir for SQLite. Mount a volume here (docker-compose / Fly / Railway).
# No VOLUME instruction and no non-root user: Railway rejects VOLUME, and its
# volumes are mounted root-owned.
RUN mkdir -p /data

CMD ["python", "-m", "hlbot"]
