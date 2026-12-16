FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    RIEPILOGHI_DATA=/app/data \
    PUID=1000 \
    PGID=100 \
    FORWARDED_ALLOW_IPS=127.0.0.1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh

# Controllo di sintassi di Python e dei template Jinja durante la build.
RUN python -c 'import ast; from pathlib import Path; [ast.parse(p.read_text(encoding="utf-8"), filename=str(p)) for p in Path("app").rglob("*.py")]; from jinja2 import Environment, FileSystemLoader; env=Environment(loader=FileSystemLoader("app/templates")); env.filters.update({name: (lambda value, *args, **kwargs: value) for name in ("euro", "hhmm", "data_it", "data_ora", "nome_mese")}); [env.get_template(p.name) for p in Path("app/templates").glob("*.html")]; print("Python and Jinja syntax OK")'

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"

# Il container parte come root solo per sistemare i permessi di /app/data,
# poi l'entrypoint passa all'utente PUID:PGID.
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
# --proxy-headers: dietro un reverse proxy legge l'IP reale del client dagli header
# X-Forwarded-*, ma solo se la richiesta arriva da un indirizzo in FORWARDED_ALLOW_IPS.
CMD ["uvicorn", "app.main:app_predefinita", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
