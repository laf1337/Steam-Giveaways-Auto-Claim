FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv

# В pyproject.toml packages = [], поэтому здесь ставятся только зависимости (слой кэшируется)
COPY pyproject.toml ./
RUN pip install --no-cache-dir .

COPY app ./app
COPY asf ./asf
COPY sql ./sql

USER 1000:1000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
