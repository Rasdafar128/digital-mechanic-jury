FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    BIND=0.0.0.0 \
    PORT=8080

WORKDIR /app
RUN groupadd --gid 10001 mechanic \
    && useradd --uid 10001 --gid mechanic --no-create-home mechanic \
    && install -d -m 0750 -o mechanic -g mechanic /app/data
COPY vendor/neurodvs/requirements.txt /tmp/neurodvs-requirements.txt
RUN python -m pip install --no-cache-dir -r /tmp/neurodvs-requirements.txt
COPY . /app/

USER mechanic:mechanic
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/api/health', timeout=3).close()"]
CMD ["python", "-m", "uvicorn", "fastapi_app:app", "--host", "0.0.0.0", "--port", "8080"]
