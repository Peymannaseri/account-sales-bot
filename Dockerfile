FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/var/lib/account-sales-bot

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .
RUN mkdir -p "$DATA_DIR"

# Database, backups and settings live here: mount a persistent folder on it.
VOLUME ["/var/lib/account-sales-bot"]

# BOT_TOKEN and ADMIN_IDS are passed as environment variables at run time.
CMD ["python", "-u", "bot.py"]
