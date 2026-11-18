FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

WORKDIR /app

# 安裝 curl (healthcheck) 與 ffmpeg (縮時影片壓縮至 Email 附件安全大小)
COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir -r requirements.txt

COPY main.py .

RUN useradd -m -u 10001 mailer \
    && mkdir -p /tmp/mailer_jobs \
    && chown -R mailer:mailer /app /tmp/mailer_jobs

USER mailer

ENV PORT=8000
EXPOSE 8000

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]

