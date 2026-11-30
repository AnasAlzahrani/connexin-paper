FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN groupadd --system app && \
    useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

COPY --chown=app:app main.py .

RUN chown -R app:app /app

EXPOSE 8080

USER app

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
