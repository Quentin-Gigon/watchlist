FROM python:3.15-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

RUN useradd --system --uid 8420 --home-dir /data watchlist \
 && install --directory --owner watchlist --mode 700 /data
WORKDIR /app
COPY watchlist watchlist
USER watchlist

# A container only answers from outside when it listens on every address, and then Watchlist insists on a password.
ENV WATCHLIST_DATA=/data WATCHLIST_HOST=0.0.0.0
VOLUME /data
EXPOSE 8420
HEALTHCHECK --start-period=10s --timeout=5s \
  CMD ["python3", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8420/healthz', timeout=4)"]
ENTRYPOINT ["python3", "-m", "watchlist"]
