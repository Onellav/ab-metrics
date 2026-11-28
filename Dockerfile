FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY pyproject.toml README.md ./
COPY ab_metrics ./ab_metrics
RUN pip install --no-cache-dir .
USER 10001

EXPOSE 8000
CMD ["uvicorn", "ab_metrics.api:app", "--host", "0.0.0.0", "--port", "8000"]
