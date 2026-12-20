FROM python:3.12.16-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /workspace
COPY simulator/requirements.txt /tmp/web3-requirements.txt
COPY ingestion/requirements.txt /tmp/streaming-requirements.txt
RUN python -m pip install --no-cache-dir --disable-pip-version-check \
      -r /tmp/web3-requirements.txt -r /tmp/streaming-requirements.txt && python -m pip check
COPY database/ database/
COPY ingestion/ ingestion/
COPY processing/ processing/
COPY simulator/local_chain.py simulator/local_chain.py
ENTRYPOINT ["python", "-m"]
