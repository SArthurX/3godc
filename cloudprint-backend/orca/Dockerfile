FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1

# 1. 安裝 OrcaSlicer 與無頭環境運作所需的系統庫
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    wget \
    libfuse2t64 \
    libgl1 \
    libglu1-mesa \
    libgomp1 \
    libwebkit2gtk-4.1-0 \
    libgtk-3-0t64 \
    xvfb \
    python3 \
    python3-pip \
    python3-venv \
    && rm -rf /var/lib/apt/lists/*

# 2. 下載官方 OrcaSlicer Linux AppImage 並解壓（自動依 TARGETARCH 選擇 x86_64 或 ARM64 aarch64 原生版本）
ARG TARGETARCH
ARG ORCA_VERSION=v2.5.4

WORKDIR /opt/orcaslicer
RUN if [ "$TARGETARCH" = "arm64" ] || [ "$(uname -m)" = "aarch64" ]; then \
        ORCA_URL="https://github.com/OrcaSlicer/OrcaSlicer/releases/download/${ORCA_VERSION}/OrcaSlicer_Linux_AppImage_Ubuntu2404_aarch64_${ORCA_VERSION}.AppImage"; \
    else \
        ORCA_URL="https://github.com/OrcaSlicer/OrcaSlicer/releases/download/${ORCA_VERSION}/OrcaSlicer_Linux_AppImage_Ubuntu2404_${ORCA_VERSION}.AppImage"; \
    fi \
    && echo "Downloading OrcaSlicer from: $ORCA_URL" \
    && wget -q "$ORCA_URL" -O OrcaSlicer.AppImage \
    && chmod +x OrcaSlicer.AppImage \
    && ./OrcaSlicer.AppImage --appimage-extract \
    && rm OrcaSlicer.AppImage \
    && chmod -R a+rX /opt/orcaslicer/squashfs-root \
    && { chmod a+x /opt/orcaslicer/squashfs-root/AppRun /opt/orcaslicer/squashfs-root/bin/* 2>/dev/null || true; } \
    && ln -s /opt/orcaslicer/squashfs-root/AppRun /usr/local/bin/orca-slicer

# 3. 建立 Python 虛擬環境並安裝依賴
WORKDIR /app
COPY requirements.txt .
RUN python3 -m venv /app/venv && \
    /app/venv/bin/pip install --no-cache-dir -r requirements.txt

# 4. 複製微服務程式碼至 /app/orca，建立持久化設定檔目錄並切換為非 root 使用者執行
COPY *.py /app/orca/

RUN useradd -m -u 10001 orca \
    && mkdir -p /app/data/profiles /app/synced_profiles /tmp/orca_jobs \
    && chown -R orca:orca /app /tmp/orca_jobs

USER orca

ENV PATH="/app/venv/bin:$PATH"
ENV PORT=8000

EXPOSE 8000

CMD ["sh", "-c", "uvicorn orca.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
