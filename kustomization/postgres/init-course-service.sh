#!/bin/sh
psql --set=ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv app_password POSTGRES_APP_PASSWORD
CREATE ROLE course_service LOGIN PASSWORD :'app_password';
CREATE DATABASE course_service OWNER course_service;
SQL
