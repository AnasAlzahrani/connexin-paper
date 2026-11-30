FROM python:3.12-slim

WORKDIR /app

COPY message_bus/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN groupadd --system app && \
    useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app && \
    mkdir -p /app/logs /app/policies

COPY --chown=app:app experiments/message_bus_hardened/main.py .
COPY --chown=app:app policies/agent_capabilities.json policies/agent_capabilities.json

RUN chown -R app:app /app

USER app

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
