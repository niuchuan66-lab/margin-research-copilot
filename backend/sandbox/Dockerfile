FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY app/sandbox_runtime.py ./sandbox_runtime.py
COPY sandbox/server.py ./server.py
USER 65534:65534
EXPOSE 8081
CMD ["python", "server.py"]
