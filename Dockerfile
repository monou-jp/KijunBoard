# SPDX-License-Identifier: AGPL-3.0-only
# KijunBoard コンテナイメージ
#   docker build -t kijunboard .
#   docker run -d -p 8080:8080 -v kijunboard-data:/data --name kijunboard kijunboard
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    KB_HOST=0.0.0.0 \
    KB_PORT=8080 \
    KB_DATA_DIR=/data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd --system --uid 10001 --home-dir /app kijunboard \
    && mkdir -p /data \
    && chown -R kijunboard /data

USER kijunboard
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:%s%s/healthz' % (os.environ.get('KB_PORT','8080'), os.environ.get('KB_URL_PREFIX','')), timeout=4)" || exit 1

CMD ["python", "app.py"]
