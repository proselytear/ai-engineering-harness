FROM python:3.12.10-slim-bookworm AS python
FROM postgres:17.4-bookworm
COPY --from=python /usr/local/ /usr/local/
RUN mkdir /audit && chown 100:1000 /audit && chmod 700 /audit
USER 100:1000
WORKDIR /lab
ENTRYPOINT ["python3", "-B", "-m", "demo"]
