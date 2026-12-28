#!/bin/sh
(
set -eu
umask 077
head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > /bootstrap/broker
chmod 0444 /bootstrap/broker
psql -v ON_ERROR_STOP=1 -U postgres -d postgres <<'SQL'
\set broker_password `cat /bootstrap/broker`
CREATE ROLE published_reader NOLOGIN;
CREATE ROLE broker LOGIN CREATEROLE NOINHERIT PASSWORD :'broker_password';
GRANT published_reader TO broker WITH ADMIN OPTION;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
CREATE TABLE source (id int PRIMARY KEY, published boolean);
INSERT INTO source VALUES (1, true), (2, false);
-- Login checks alone do not stop a session which was opened before revocation.
CREATE VIEW visible WITH (security_barrier=true) AS
  SELECT id FROM source WHERE published AND EXISTS (
    SELECT FROM pg_roles
    WHERE rolname = session_user AND rolcanlogin AND rolvaliduntil > statement_timestamp()
  );
GRANT SELECT ON visible TO published_reader;
SQL
)
