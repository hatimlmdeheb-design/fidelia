FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN useradd --system --uid 10001 --home /app fidelia
COPY pyproject.toml ./
RUN python -c "import tomllib;print('\\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > /tmp/req.txt \
 && pip install -r /tmp/req.txt
COPY . .
RUN mkdir -p /data/uploads && chown -R fidelia /data
USER fidelia
ENV UPLOAD_DIR=/data/uploads
EXPOSE 8000
# API by default; the compose file overrides the command for worker / beat / migrations
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4", "--proxy-headers", "--forwarded-allow-ips", "*"]
