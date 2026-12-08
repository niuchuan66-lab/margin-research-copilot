FROM node:22-alpine AS web

WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm config set registry https://registry.npmmirror.com && npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_ENV=production \
    FRONTEND_DIST=/app/frontend_dist \
    DATA_DIR=/mnt/workspace/data \
    UPLOAD_DIR=/mnt/workspace/data/uploads

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 libseccomp2 \
    && rm -rf /var/lib/apt/lists/*

COPY deploy/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    --extra-index-url https://pypi.org/simple \
    -r requirements.txt

COPY backend/app ./app
COPY backend/sandbox ./sandbox
COPY deploy/*.py ./deploy/
RUN python deploy/prepare_embedded_sandbox.py /opt/margin-sandbox-root \
    && python deploy/isolated_worker.py /opt/margin-sandbox-root --self-test
COPY --from=web /web/dist ./frontend_dist

ARG BUILD_SHA=unknown
ENV BUILD_SHA=$BUILD_SHA
HEALTHCHECK --interval=30s --timeout=3s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/api/v1/health/ready', timeout=2)"

EXPOSE 7860

CMD ["python", "deploy/start.py"]
