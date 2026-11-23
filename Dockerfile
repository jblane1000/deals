FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY templates ./templates
COPY static ./static
COPY scripts ./scripts

RUN mkdir -p /app/data

# The app shells out to the `flipp` CLI (a Node program, engines >=18). Debian bookworm ships
# nodejs 18, which satisfies it; the package itself is mounted read-only at /opt/flipp-cli from
# the host (see docker-compose.yml) and exposed on PATH by this symlink. Without the mount the
# symlink dangles and every search degrades instead of crashing — /healthz stays up.
RUN apt-get update \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*
RUN printf '#!/bin/sh\nexec node /opt/flipp-cli/bin/flipp.js "$@"\n' > /usr/local/bin/flipp \
    && chmod 755 /usr/local/bin/flipp

EXPOSE 8093

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8093"]
