FROM python:3.15-slim

RUN useradd --create-home --user-group --shell /usr/sbin/nologin sellable

WORKDIR /app

# Dependencies first, so a source change does not reinstall the world.
COPY apps/api/requirements.txt /app/apps/api/requirements.txt
RUN pip install --no-cache-dir -r /app/apps/api/requirements.txt

# Only what the server needs to run. Copying the whole tree would drag in
# the local virtualenv, the SQLite file and the build log.
COPY apps /app/apps
COPY missions /app/missions
COPY docs/generated /app/docs/generated
COPY pyproject.toml /app/pyproject.toml
COPY data/.gitkeep /app/data/.gitkeep

ENV PORT=8000
EXPOSE 8000

RUN install -d -m 0750 -o sellable -g sellable /app/data
USER sellable
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import http.client, os, sys; c = http.client.HTTPConnection('127.0.0.1', int(os.environ['PORT']), timeout=3); c.request('GET', '/health'); sys.exit(c.getresponse().status != 200)"

# No credentials are baked in. With none supplied the app runs on the
# simulated provider and says so on every surface.
CMD ["sh", "-c", "uvicorn apps.api.main:app --host 0.0.0.0 --port ${PORT}"]
