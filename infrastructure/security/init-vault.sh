#!/bin/sh
# Run inside the dev container. No root token or initial password leaves this boundary.
set -eu
umask 077
vault server -dev -dev-listen-address=127.0.0.1:8200 >/dev/null 2>&1 &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
trap 'exit 0' TERM INT
for i in $(seq 1 80); do
  if vault token lookup >/dev/null 2>&1; then break; fi
  sleep .25
done
vault secrets enable database
vault write database/config/lab - <<JSON
{
  "plugin_name": "postgresql-database-plugin",
  "allowed_roles": ["reader","short"],
  "connection_url": "postgresql://{{username}}:{{password}}@127.0.0.1:5432/postgres?sslmode=disable",
  "username": "broker", "password": "$(cat /bootstrap/broker)"
}
JSON
for role in reader short; do
  ttl=90s
  if [ "$role" = short ]; then ttl=8s; fi
  vault write database/roles/"$role" - <<JSON
{
  "db_name": "lab", "default_ttl": "$ttl", "max_ttl": "$ttl",
  "creation_statements": [
    "CREATE ROLE \\"{{name}}\\" LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}';",
    "GRANT published_reader TO \\"{{name}}\\";"],
  "revocation_statements": ["ALTER ROLE \\"{{name}}\\" NOLOGIN;"]
}
JSON
done
vault policy write operator - <<'HCL'
path "database/creds/reader" { capabilities = ["read"] }
path "database/creds/short" { capabilities = ["read"] }
path "sys/leases/revoke/database/creds/reader/*" { capabilities = ["update"] }
HCL
while kill -0 "$pid" 2>/dev/null; do
  vault token create -policy=operator -no-default-policy -ttl=1h -field=token > /operator/.next
  mv -f /operator/.next /operator/token
  touch /dev/shm/ready
  sleep 1800 &
  wait $!
done
