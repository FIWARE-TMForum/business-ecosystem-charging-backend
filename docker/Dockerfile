# Python version of both stages; override with --build-arg PYTHON_VERSION=x.y
ARG PYTHON_VERSION=3.9

# Build the Python dependencies apart, so that the tools needed for it do not end up in the image
FROM python:${PYTHON_VERSION}-slim-bookworm AS build

RUN apt-get update && apt-get -y install --no-install-recommends gcc libc6-dev

COPY requirements.txt .
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt


FROM python:${PYTHON_VERSION}-slim-bookworm

LABEL MAINTAINER="Future Internet Consulting and Development Solutions S.L."

ENV LOGLEVEL=info
ENV VERSION=master
ENV PATH=/opt/venv/bin:$PATH

# cron runs the scheduled tasks
RUN apt-get update && apt-get -y install --no-install-recommends cron && \
    rm -rf /var/lib/apt/lists/*

COPY --from=build /opt/venv /opt/venv

WORKDIR /opt/business-ecosystem-charging-backend/

COPY src/ src/
RUN mkdir -p ./src/media/bills ./src/media/assets ./src/plugins

COPY ./docker/entrypoint.sh /

EXPOSE 8006

ENTRYPOINT ["/entrypoint.sh"]
