# ISPL Analytics: the page plus the live season from the ISPL scoring API.
# Settings come from the environment (set them in Coolify, never in this file):
#   ISPL_API_URL   the scoring API, ending in /api (staging: http://staging.cricket-21.com/ISPL_API/api)
#   ISPL_API_KEY   the scoring API's key (secret)
#   ISPL_LIVE_SEASON  defaults to 4
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    ISPL_SOURCE=api \
    ISPL_PORT=8080 \
    ISPL_HOST=0.0.0.0 \
    ISPL_LIVE_SEASON=4

WORKDIR /app
COPY server/service.py server/sources.py server/transform.py \
     server/index.html server/history.json server/history_meta.json \
     server/over_totals.json server/keepers.json server/played.json ./

RUN useradd --create-home --uid 10001 ispl && chown -R ispl /app
USER ispl

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4).status == 200 else 1)"

CMD ["python", "service.py"]
