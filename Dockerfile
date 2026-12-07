FROM harbor.dataknife.net/dockerhub/library/python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    INFERGE_HOST=0.0.0.0 \
    INFERGE_PORT=8080

COPY pyproject.toml README.md LICENSE /app/
COPY src/ /app/src/

RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 1000 inferge \
    && mkdir -p /data \
    && chown -R inferge:inferge /app /data

USER inferge
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz')"

CMD ["uvicorn", "inferge.app:app", "--host", "0.0.0.0", "--port", "8080"]
