# The start of an in-place upgrade's command. scripts/aws-deploy reads this
# file and sends it over SSM, so it runs on the server whatever commit the
# server's checkout is on: once on its own, as a check before the deploy
# changes anything, and again ahead of the upgrade. It makes sure that only one
# deploy changes the server's checkout, .env and Docker Compose services at a
# time:
#
# - It waits for the server's first start (infra/bootstrap.sh.tftpl) to end:
#   until then, bootstrap is cloning the checkout and starting the services
#   itself. It waits while cloud-init is still running bootstrap, for up to 40
#   minutes. A first start that was cut off, such as by a reboot, leaves no
#   marker, so once cloud-init has finished the upgrade goes ahead without one.
# - It takes the deploy lock, waiting up to 10 minutes for an earlier upgrade
#   that still holds it, such as one a deploy stopped watching. The lock is
#   held until the command ends, and the system releases it if the command is
#   killed, so none is left behind.
#
# Either wait running out stops the command before it changes anything. The
# GROUNDLINE_ variables are for tests.
markers="${GROUNDLINE_MARKER_DIR:-/var/lib/groundline}"
lock="${GROUNDLINE_DEPLOY_LOCK:-/run/lock/groundline-deploy}"
poll="${GROUNDLINE_LOCK_POLL_SECONDS:-5}"
until="$(($(date +%s) + ${GROUNDLINE_BOOTSTRAP_WAIT_SECONDS:-2400}))"
until [ -e "$markers/bootstrap-done" ] || [ -e "$markers/bootstrap-failed" ]; do
  if ! cloud-init status 2>/dev/null | grep -q 'status: running'; then
    # Checked again: bootstrap may have just left its marker and ended.
    [ -e "$markers/bootstrap-done" ] || [ -e "$markers/bootstrap-failed" ] \
      || echo "groundline: the server's first start ended without finishing (/var/log/groundline-bootstrap.log says how far it got); upgrading it anyway"
    break
  fi
  if [ "$(date +%s)" -ge "$until" ]; then
    echo "groundline: the server is still starting for the first time, so it wasn't upgraded. Run make aws-deploy again once it has started (make aws-smoke says when)." >&2
    exit 1
  fi
  sleep "$poll"
done
if [ -e "$markers/bootstrap-failed" ] && [ ! -e "$markers/bootstrap-done" ]; then
  echo "groundline: the server's first start failed (/var/log/groundline-bootstrap.log says where); upgrading it anyway"
fi
exec 9>>"$lock"
if ! flock --nonblock 9; then
  echo "groundline: another deploy is changing the server ($(cat "$lock" 2>/dev/null || echo "started at an unknown time")); waiting up to 10 minutes for it to finish"
  flock --wait "${GROUNDLINE_LOCK_WAIT_SECONDS:-600}" 9 || {
    echo "groundline: another deploy is still changing the server ($(cat "$lock" 2>/dev/null || echo "started at an unknown time")), so this one changed nothing. Run make aws-deploy again once it has finished." >&2
    exit 1
  }
fi
echo "started at $(date -u +%Y-%m-%dT%H:%M:%SZ)" >"$lock"
