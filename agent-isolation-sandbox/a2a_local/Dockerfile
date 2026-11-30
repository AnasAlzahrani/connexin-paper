FROM python:3.12-slim

WORKDIR /app

RUN groupadd --system app && \
    useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

COPY --chown=app:app transport_router.py .

USER app

CMD ["python3", "transport_router.py"]
