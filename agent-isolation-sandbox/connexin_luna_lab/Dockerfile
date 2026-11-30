FROM python:3.12-slim

RUN useradd --create-home --uid 10001 appuser
WORKDIR /app
COPY app.py safety.py /app/
RUN chmod 0555 /app && chmod 0444 /app/app.py /app/safety.py
USER 10001:10001

EXPOSE 8080
CMD ["python3", "/app/app.py"]
