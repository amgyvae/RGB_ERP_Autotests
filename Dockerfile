FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive \
    TZ=Asia/Almaty \
    PYTHONIOENCODING=utf-8 \
    PYTHONUNBUFFERED=1 \
    HEADLESS=1 \
    AUTOTEST_SERVER_HOST=0.0.0.0 \
    AUTOTEST_SERVER_PORT=8095

# Устанавливаем Chromium, ChromeDriver, Java 17 (для Headless NCALayer ЭЦП) и системные библиотеки
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    tzdata \
    procps \
    fonts-dejavu-core \
    fonts-liberation \
    openjdk-17-jre-headless \
    chromium \
    chromium-driver \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

ENV CHROME_BIN=/usr/bin/chromium \
    CHROMEDRIVER_PATH=/usr/bin/chromedriver

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/logs /app/screens /app/certs /root/Downloads

EXPOSE 8095

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8095/api/autotest/health || exit 1

CMD ["python3", "-u", "autotest_server.py"]
