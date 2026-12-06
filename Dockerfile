FROM python:3.14.0-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY run.py inspect_run.py ./
COPY src/ src/
COPY tests/ tests/

RUN mkdir /app/runs && chown 10001:10001 /app/runs

USER 10001:10001
CMD ["python", "run.py"]
