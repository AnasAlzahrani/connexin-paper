FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY . /app
RUN chmod -R a+rX /app
RUN groupadd --system --gid 10001 agentcom \
    && useradd --system --uid 10001 --gid 10001 --home-dir /nonexistent --shell /usr/sbin/nologin agentcom
USER 10001:10001

CMD ["python", "-m", "uvicorn", "platform.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
