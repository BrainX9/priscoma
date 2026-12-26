# Dockerfile für Priscoma

FROM python:3.12-slim

ARG PRISCOMA_LEGACY_IMAGE=0

# Umgebungsvariablen. GUNICORN_CMD_ARGS enthält die Standardoptionen
# für gunicorn und lässt sich in .env überschreiben.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PRISCOMA_IMAGE=1 \
    PRISCOMA_LEGACY_IMAGE=${PRISCOMA_LEGACY_IMAGE} \
    GUNICORN_CMD_ARGS="--bind 0.0.0.0:8000 --workers 2 --timeout 300 --no-control-socket"

# Arbeitsverzeichnis
WORKDIR /app

# gettext für die Übersetzungen (makemessages, compilemessages);
# tesseract (Deutsch, Englisch) und poppler (pdftoppm) für die lokale
# Texterkennung in Scans und Fotos (KI-Assistent, Version 0.8b).
# apt-get upgrade (0.4.0): Sicherheitskorrekturen von Debian einspielen,
# die das Basis-Image noch nicht enthält.
# APT_REFRESH (0.12.0): Der Workflow setzt bei jedem Lauf einen neuen Wert,
# damit diese Schicht nicht aus dem Build-Cache kommt.
ARG APT_REFRESH=local
RUN echo "apt refresh: ${APT_REFRESH}" \
    && apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends gettext \
        tesseract-ocr tesseract-ocr-deu tesseract-ocr-eng poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# Abhängigkeiten installieren. Danach pip selbst entfernen (0.4.0): Im
# Betrieb wird es nicht gebraucht, und es bringt eine eigene Kopie von
# Teilen von setuptools mit, für die Sicherheitsmeldungen bestehen.
# ensurepip enthält pip noch einmal als Paketdatei.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip uninstall -y pip \
    && rm -rf /usr/local/lib/python3.12/ensurepip

# Startskript außerhalb von /app, damit es auch mit eingebundenem Code
# (Entwicklung) erhalten bleibt
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

# Anwendung kopieren
COPY . .

# Arbeitskopien und Build-Kontexte können eine restriktive umask haben
# (z. B. 0600-Dateien). Der Laufzeitbenutzer muss Quellcode und Migrationen
# lesen können; der Code bleibt durch fehlende Schreibrechte unveränderlich.
RUN chmod -R a+rX /app

# Statische Dateien für whitenoise einsammeln und Übersetzungen kompilieren.
# Beim Bauen gibt es weder Secrets noch Datenbank, daher Platzhalter nur für
# diese Befehle.
RUN PRISCOMA_IMAGE= SECRET_KEY=build-only DATABASE_URL=sqlite:////tmp/build.sqlite3 \
    sh -c "python manage.py collectstatic --noinput && python manage.py compilemessages --verbosity 0"

# Die App läuft nicht als root. Seit 0.9.0 startet der Container als root,
# das Startskript setzt den Besitzer der Ordner media und config auf
# APP_UID:APP_GID (Standard 1000) und wechselt dann mit setpriv zu diesem
# Benutzer. Der Code im Image ist nur lesbar.
RUN groupadd --gid 1000 app && useradd --uid 1000 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/media /config

EXPOSE 8000

ENTRYPOINT ["entrypoint.sh"]
CMD ["gunicorn", "config.wsgi"]
