# Execution image for Open Research Studio runs (used when Docker is available).
# Build:  make worker-image      (or: docker build -t ors-worker:latest worker/)
# Runs are started with --network none, a read-only root filesystem, dropped capabilities,
# a non-root user, and memory/CPU/process limits (see backend/app/services/execution/sandbox.py).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MPLBACKEND=Agg PIP_NO_CACHE_DIR=1

RUN pip install --no-cache-dir \
      "pandas>=2.2,<4" "numpy>=1.26,<3" "scipy>=1.13,<2" "statsmodels>=0.14,<1" \
      "scikit-learn>=1.5,<2" "pyarrow>=16" "openpyxl>=3.1,<4" "defusedxml>=0.7" "pdfplumber>=0.11,<1" \
 && useradd --uid 1000 --create-home runner

USER 1000:1000
WORKDIR /job
CMD ["python", "-c", "print('ors-worker: pass a script to run')"]
