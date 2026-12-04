#!/bin/sh
# Crea la base de Evolution API dentro del mismo Postgres (solo corre la primera vez,
# cuando el volumen de datos está vacío).
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
  SELECT 'CREATE DATABASE evolution' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'evolution')\gexec
SQL
