FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# Set INSTALL_EMBEDDINGS=true to add local sentence-transformers (large download, true semantic embeddings).
ARG INSTALL_EMBEDDINGS=false

COPY backend/requirements.txt /app/requirements.txt
RUN pip install -r requirements.txt \
    && if [ "$INSTALL_EMBEDDINGS" = "true" ]; then pip install sentence-transformers; fi

COPY backend/ /app/

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/assets /data \
    && chown -R appuser /app /data
USER appuser

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health').status==200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
