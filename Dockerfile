FROM python:3.12.10-slim-bookworm
WORKDIR /opt/platform
COPY harness/ harness/
COPY docker/runner.py /opt/runner.py
ENV PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["python3", "-I", "/opt/runner.py"]
