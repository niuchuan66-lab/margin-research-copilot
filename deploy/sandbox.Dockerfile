FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=7860 SANDBOX_REQUIRE_TOKEN=1
WORKDIR /app
COPY backend/app/sandbox_runtime.py ./sandbox_runtime.py
COPY backend/sandbox/server.py ./server.py
USER 65534:65534
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/health', timeout=2)"
CMD ["python", "server.py"]
