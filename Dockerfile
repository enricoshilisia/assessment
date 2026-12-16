# CPS Assess. BUILD_PLAN §14.
#
# One image serves web, worker and beat; the command differs per service.
# The worker image ships PowerShell 7 and ExchangeOnlineManagement because the
# Tier B sidecar has no Python equivalent (§13.3), and LibreOffice because PDF
# generation is a conversion of the generated Word document (§3).

FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=config.settings.production

WORKDIR /app

# System dependencies:
#   libreoffice-writer  — headless .docx → .pdf conversion (§3)
#   fonts-liberation    — without these the PDF substitutes fonts and the
#                         branded template no longer matches the Word original
#   powershell          — Tier B compliance sidecar (§13.3)
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
        libreoffice-writer \
        fonts-liberation \
        curl \
        ca-certificates \
        gnupg \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
        | gpg --dearmor -o /usr/share/keyrings/microsoft.gpg \
    && echo "deb [arch=amd64 signed-by=/usr/share/keyrings/microsoft.gpg] \
        https://packages.microsoft.com/debian/12/prod bookworm main" \
        > /etc/apt/sources.list.d/microsoft.list \
    && apt-get update && apt-get install -y --no-install-recommends powershell \
    && apt-get purge -y build-essential \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

# Only what the sidecar needs. The full Microsoft.Graph meta-module is ~40
# modules and hits the same long-path and size problems described in the
# assessment runbook §1.3.
RUN pwsh -NoProfile -Command \
    "Install-Module ExchangeOnlineManagement -Scope AllUsers -Force -AllowClobber"

COPY pyproject.toml ./
RUN pip install --upgrade pip setuptools wheel \
    && pip install -e ".[postgres,collectors,prod]"

COPY . .

RUN python manage.py collectstatic --noinput --settings=config.settings.dev

# Never run as root; the sidecar writes the Tier B certificate to a temp file
# and a compromised worker should not own the filesystem.
RUN useradd --create-home --shell /bin/bash cps && chown -R cps:cps /app
USER cps

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:8000/health/ || exit 1

CMD ["gunicorn", "config.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "4", \
     "--timeout", "120", \
     "--access-logfile", "-"]
