#!/bin/sh
# Creates the application role WITHOUT superuser / BYPASSRLS so Row-Level Security is enforced.
set -eu
psql -v ON_ERROR_STOP=1 -U postgres <<SQL
CREATE ROLE fidelia LOGIN PASSWORD '${APP_DB_PASSWORD}' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE fidelia OWNER fidelia;
\c fidelia
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
GRANT pg_read_all_stats TO fidelia;
SQL
