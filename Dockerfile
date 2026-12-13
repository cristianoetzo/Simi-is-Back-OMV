FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    RIEPILOGHI_DATA=/app/data

WORKDIR /app

RUN mkdir -p /app/data/uploads /app/data/backups /app/data/logs

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY . .

# Validate Python syntax and parse all Jinja templates during the image build.
RUN python -c 'import ast; from pathlib import Path; [ast.parse(p.read_text(encoding="utf-8"), filename=str(p)) for p in Path("app").rglob("*.py")]; from jinja2 import Environment, FileSystemLoader; env=Environment(loader=FileSystemLoader("app/templates")); env.filters.update({name: (lambda value, *args, **kwargs: value) for name in ("euro", "hhmm", "data_it", "data_ora", "nome_mese")}); [env.get_template(p.name) for p in Path("app/templates").glob("*.html")]; print("Python and Jinja syntax OK")'

EXPOSE 8000

CMD ["uvicorn", "app.main:app_predefinita", "--factory", "--host", "0.0.0.0", "--port", "8000"]
