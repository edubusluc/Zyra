# syntax=docker/dockerfile:1
# Dos imágenes desde el mismo código: `web` (gunicorn, la última etapa, por defecto) y `scheduler`
# (run_scheduler, con Chromium para el scraping de SNP). Así la web no lleva un navegador.
# La base va fijada por digest (python:3.11-slim-bookworm); se actualiza a mano a una versión nueva.
FROM python:3.11-slim-bookworm@sha256:a83ba18aef0f865b1a4a611c2cf460fe446f2795673bbb9fe43be570439e3b39 AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

# 1) Dependencias: esta capa solo cambia si cambia requirements.txt.
COPY requirements.txt .
RUN pip install --no-cache-dir --only-binary :all: --require-hashes -r requirements.txt

# 2) Código y estáticos (se sirven con WhiteNoise, con el hash en el nombre).
COPY manage.py ./
COPY zyra ./zyra
COPY locale ./locale
COPY static ./static
COPY api ./api
COPY backoffice ./backoffice
COPY call ./call
COPY callLog ./callLog
COPY core ./core
COPY data_analyse ./data_analyse
COPY friends ./friends
COPY match ./match
COPY penalty ./penalty
COPY performance ./performance
COPY players ./players
COPY team ./team
# Datos de partida (se cargan a mano con `python populate_db.py`, ver docs/despliegue.md).
COPY populate ./populate
COPY populate_db.py ./
# Claves desechables generadas aquí mismo: collectstatic las exige pero no las usa, y no quedan en la imagen.
RUN DJANGO_DEBUG=False \
    DJANGO_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_urlsafe(64))')" \
    FIELD_ENCRYPTION_KEY="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')" \
    ADMIN_URL=solo-para-collectstatic/ DJANGO_ALLOWED_HOSTS=localhost EMAIL_HOST_PASSWORD=solo-para-collectstatic \
    python manage.py collectstatic --noinput

# 3) Usuario sin privilegios; media/ es un volumen que debe poder escribir.
RUN useradd --create-home zyra \
 && mkdir -p /app/media \
 && chown -R zyra: /app/media
USER zyra

# Lanzador de procesos: lo único que necesita Chromium.
FROM base AS scheduler
USER root
RUN playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/* \
 && chown -R zyra: /ms-playwright
USER zyra
CMD ["python", "manage.py", "run_scheduler", "--loop"]

# Web: última etapa, la que construye `docker build` sin --target.
FROM base AS web
EXPOSE 8000
CMD ["gunicorn", "zyra.wsgi", "--bind", "0.0.0.0:8000", "--workers", "5", "--worker-class", "gthread", "--threads", "4", "--timeout", "60", "--graceful-timeout", "30", "--max-requests", "5000", "--max-requests-jitter", "500", "--limit-request-line", "4094", "--access-logfile", "-"]
