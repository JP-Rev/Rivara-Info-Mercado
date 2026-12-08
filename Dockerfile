# Info Mercado: API + interfaz en un solo contenedor (equivalente al molde B del
# contrato de Rivara-Infraestructura, con backend Python en vez de Node).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Usuario sin privilegios (UID 1000). /storage/infomercado tiene que ser suyo:
#   sudo chown -R 1000:1000 /storage/infomercado
RUN useradd --create-home --uid 1000 app && mkdir -p /data && chown app:app /data
USER app

EXPOSE 80
# 127.0.0.1 y no localhost: ver contrato §3.2 (localhost puede resolver a ::1).
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:80/api/health', timeout=4).status == 200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "80"]
