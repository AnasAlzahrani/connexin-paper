FROM python:3.12-slim

WORKDIR /app

RUN groupadd --system app && \
    useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

COPY --chown=app:app manual_client.py .

USER app

CMD ["python3", "manual_client.py", "help"]
