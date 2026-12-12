FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# 僅安裝 curl 供 Docker healthcheck 使用（縮時影片改存 R2 提供連結，不再需要 ffmpeg）
COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt

COPY *.py /app/mailer/

RUN useradd -m -u 10001 mailer \
    && chown -R mailer:mailer /app

USER mailer

ENV PORT=8000
EXPOSE 8000

CMD ["sh", "-c", "uvicorn mailer.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
