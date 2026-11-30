FROM python:3.12-slim

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app --uid 10001 app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY config.py /app/config.py
COPY executor.py /app/executor.py
COPY server.py /app/server.py
COPY client.py /app/client.py
RUN chown -R app:app /app

USER app

EXPOSE 8080

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8080"]
