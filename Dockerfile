FROM python:3.12-alpine
WORKDIR /app
COPY app/ /app/
ENV PORT=8765 DATA_DIR=/data PYTHONUNBUFFERED=1
VOLUME ["/data"]
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/api/health')" || exit 1
CMD ["python", "/app/server.py"]
