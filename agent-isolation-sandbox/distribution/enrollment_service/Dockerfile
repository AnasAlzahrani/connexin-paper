FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY service.py /app/service.py
RUN useradd -u 10001 -r -s /usr/sbin/nologin connexin
USER 10001
EXPOSE 8080
CMD ["uvicorn", "service:app", "--host", "127.0.0.1", "--port", "8080"]
