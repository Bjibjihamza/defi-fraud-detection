FROM python:3.12.16-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /workspace
COPY simulator/requirements.txt /tmp/web3.txt
COPY ingestion/requirements.txt /tmp/stream.txt
COPY machine_learning/requirements.txt /tmp/ml.txt
RUN python -m pip install --no-cache-dir --disable-pip-version-check \
      -r /tmp/web3.txt -r /tmp/stream.txt -r /tmp/ml.txt && python -m pip check
COPY database/ database/
COPY ingestion/ ingestion/
COPY processing/ processing/
COPY machine_learning/ machine_learning/
COPY simulator/local_chain.py simulator/local_chain.py
COPY audit/ audit/
ENTRYPOINT ["python", "-m"]
