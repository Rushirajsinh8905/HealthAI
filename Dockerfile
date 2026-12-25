FROM python:3.11-slim-bookworm
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=2 \
    OPENBLAS_NUM_THREADS=2 MPLCONFIGDIR=/tmp/matplotlib
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 10001 healthai
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.10.0 \
    && python -m pip install --no-cache-dir -r requirements.txt && python -m pip check
COPY backend/ ./backend/
COPY machine_learning/__init__.py ./machine_learning/
COPY machine_learning/inference/ ./machine_learning/inference/
COPY machine_learning/models/ ./machine_learning/models/
COPY data/health_lifestyle_dataset.csv ./data/
USER healthai
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/', timeout=4)"]
CMD ["python", "-m", "uvicorn", "backend.prediction_api:app", "--host", "0.0.0.0", "--port", "8000"]
