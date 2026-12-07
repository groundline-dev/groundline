# The end of an in-place upgrade's command: makes Caddy load the Caddyfile
# refresh-address last wrote, so a running Caddy picks up a changed address or
# access setting. scripts/aws-deploy reads this file and sends it over SSM, as
# it does infra/server/deploy-lock.sh, so it runs whatever commit the upgrade
# checked out, including an older one without this file. It runs in the
# server's checkout.
#
# A Caddy that Compose has just started already read the file, but its admin
# endpoint takes a moment to listen, so a refused connection or a restarting
# container is retried for about a minute. Any other error, such as an invalid
# Caddyfile, fails at once. The GROUNDLINE_ variables are for tests.
reload_tries="${GROUNDLINE_RELOAD_ATTEMPTS:-12}"
reload_try=1
while :; do
  if reload_output="$(docker compose exec -T caddy \
    caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile 2>&1)"; then
    echo "groundline HTTPS: Caddy loaded the current configuration"
    break
  fi
  if ! printf '%s\n' "$reload_output" | grep -q -i -e 'connection refused' -e 'is restarting'; then
    reload_reason="Caddy refused the configuration"
  elif [ "$reload_try" -ge "$reload_tries" ]; then
    reload_reason="Caddy wasn't ready to reload after $reload_tries tries"
  else
    reload_try=$((reload_try + 1))
    sleep "${GROUNDLINE_RELOAD_WAIT_SECONDS:-5}"
    continue
  fi
  printf '%s\n' "$reload_output" >&2
  echo "groundline HTTPS: $reload_reason. Its state and latest logs:" >&2
  docker compose ps caddy >&2 || true
  docker compose logs --no-color --tail 50 caddy >&2 || true
  exit 1
done
