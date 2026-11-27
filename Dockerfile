# Invoice to Tower CSV web app, served by Waitress on port 5000.
#
# The database is a separate PostgreSQL container (see docker-compose.yml); the app gets it
# through DATABASE_URL and fills a new database with db/seed_barcodes.sql before serving.
# Secrets (DEEPSEEK_API_KEY, the database password) come from the environment at run time and
# are never baked into the image. 

# --- Build stage: install the Python packages into a self-contained virtualenv ---------------
FROM python:3.12-slim AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN python -m venv /opt/venv
COPY requirements.txt /tmp/requirements.txt
# The app never installs anything at run time, so the installers are left behind.
RUN /opt/venv/bin/pip install -r /tmp/requirements.txt \
    && /opt/venv/bin/pip uninstall -y pip setuptools wheel

# --- Run stage: only the virtualenv and the app's own code --------------------------------------
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# No pip in the final image either: nothing is installed after the build.
RUN pip uninstall -y pip setuptools wheel 2>/dev/null; \
    useradd --create-home --uid 1000 app

WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY invoice_extractor/ invoice_extractor/
COPY web/ web/
COPY db/ db/
RUN mkdir -p /app/logs && chown app:app /app/logs

USER app
EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/healthz', timeout=4)"

CMD ["python", "-m", "web.serve", "--host", "0.0.0.0", "--port", "5000"]
