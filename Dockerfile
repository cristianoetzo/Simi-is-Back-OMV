FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    RIEPILOGHI_DATA=/app/data

WORKDIR /app

RUN mkdir -p /app/data/uploads /app/data/backups /app/data/logs

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

CMD ["uvicorn", "app.main:app_predefinita", "--factory", "--host", "0.0.0.0", "--port", "8000"]
