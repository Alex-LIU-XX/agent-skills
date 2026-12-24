#!/usr/bin/env bash
# push_via_vpn_ns.sh — run a command (default: git push inside a git repo)
# inside a fresh user+net namespace after connecting a TUN-based VPN.
#
# Works for git clone / fetch / pull / push / ls-remote and any other command.
# Why: in containers without CAP_NET_ADMIN, the VPN client cannot create its
# TUN interface. `unshare -Urn` gives CAP_NET_ADMIN inside a new netns, and
# slirp4netns from the parent netns supplies the external connectivity.
#
# Usage: push_via_vpn_ns.sh --vpn-connect <cmd> [options] [-- <command...>]
set -euo pipefail

usage() {
  cat <<'EOF'
Usage:
  push_via_vpn_ns.sh --vpn-connect <cmd> [options] [-- <command...>]

Runs <command...> (default: git push, only inside a git repository) inside a
fresh user+net namespace with slirp4netns networking, after --vpn-connect
succeeds. Any git command works, e.g. clone / fetch / pull / push / ls-remote.

Options:
  --vpn-connect <cmd>     Command that connects the VPN (required). It runs inside
                          the new namespace. Keep credentials in env vars, not
                          in the command string.
  --vpn-disconnect <cmd>  Optional command to disconnect the VPN on exit.
  --vpn-cleanup <cmd>     Optional extra cleanup command (e.g. pkill -x UniVPNCS)
                          run after --vpn-disconnect.
  --vpn-pass-file <path>  Read the VPN password from a local absolute file into
                          the env var named by --vpn-pass-env before connecting.
                          The password never appears on the command line.
  --vpn-pass-env <name>   Env var to receive --vpn-pass-file content; default
                          UNIVPN_PASS.
  --vpn-iface <name>      VPN interface that must exist after connect
                          (default: cnem_vnic; use '' to skip the check).
  --dns <ip>              Temporarily point /etc/resolv.conf at this DNS server
                          while the command runs (restored on exit).
  --workdir <dir>         Run the command in <dir> (must exist; validated before
                          the VPN is connected).
  --slirp-iface <name>    TAP name created by slirp4netns (default: tap0).
  --wait <sec>            Max seconds to wait for the TAP interface (default: 30).
  --ssh-direct            Set GIT_SSH_COMMAND to bypass a dead local
                          ProxyCommand (accept-new host key + SSH keepalive)
                          once the VPN is up.
  -h, --help              Show this help.

Environment:
  VPN_CONNECT, VPN_DISCONNECT, VPN_CLEANUP, VPN_IFACE, VPN_DNS, WORKDIR,
  SLIRP_IFACE, VPN_WAIT_SEC, VPN_SSH_DIRECT (1/0), VPN_PASS_FILE, VPN_PASS_ENV.
  CLI options override these.

Exit status: the command's exit status, or non-zero on setup failure.

Examples:
  export <PASSWORD_ENV>=...   # read -rsp, do not write to disk/history
  bash <skills>/univpn-git-push/push_via_vpn_ns.sh \
    --vpn-connect "$HOME/bin/<vpn-connect>" \
    --vpn-disconnect "$HOME/bin/<vpn-disconnect>" \
    --dns <internal-dns> --ssh-direct -- git push origin <branch>

  # Or load the password from a local chmod-600 file (never in argv/history):
  bash <skills>/univpn-git-push/push_via_vpn_ns.sh \
    --vpn-pass-file "$HOME/.config/univpn/pass" \
    --vpn-connect "$HOME/bin/<vpn-connect>" \
    --dns <internal-dns> --ssh-direct -- git push origin <branch>

  # clone an internal repository into <repo-dir>
  bash <skills>/univpn-git-push/push_via_vpn_ns.sh \
    --vpn-connect "$HOME/bin/<vpn-connect>" \
    --vpn-disconnect "$HOME/bin/<vpn-disconnect>" \
    --ssh-direct --workdir <parent-dir> \
    -- git clone --progress git@<git-host>:<group>/<repo>.git <repo-dir>
EOF
}

INNER=0
if [ "${1:-}" = "--inner" ]; then
  INNER=1
  shift
fi

VPN_CONNECT="${VPN_CONNECT:-}"
VPN_DISCONNECT="${VPN_DISCONNECT:-}"
VPN_CLEANUP="${VPN_CLEANUP:-}"
VPN_PASS_FILE="${VPN_PASS_FILE:-}"
VPN_PASS_ENV="${VPN_PASS_ENV:-UNIVPN_PASS}"
VPN_IFACE="${VPN_IFACE:-cnem_vnic}"
VPN_DNS="${VPN_DNS:-}"
WORKDIR="${WORKDIR:-}"
SLIRP_IFACE="${SLIRP_IFACE:-tap0}"
WAIT_SEC="${VPN_WAIT_SEC:-30}"
SSH_DIRECT="${VPN_SSH_DIRECT:-0}"

ORIG_ARGS=("$@")
CMD=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --vpn-connect) VPN_CONNECT="${2:?missing value}"; shift 2 ;;
    --vpn-disconnect) VPN_DISCONNECT="${2:?missing value}"; shift 2 ;;
    --vpn-cleanup) VPN_CLEANUP="${2:?missing value}"; shift 2 ;;
    --vpn-pass-file) VPN_PASS_FILE="${2:?missing value}"; shift 2 ;;
    --vpn-pass-env) VPN_PASS_ENV="${2:?missing value}"; shift 2 ;;
    --vpn-iface) VPN_IFACE="${2:?missing value}"; shift 2 ;;
    --dns) VPN_DNS="${2:?missing value}"; shift 2 ;;
    --workdir) WORKDIR="${2:?missing value}"; shift 2 ;;
    --slirp-iface) SLIRP_IFACE="${2:?missing value}"; shift 2 ;;
    --wait) WAIT_SEC="${2:?missing value}"; shift 2 ;;
    --ssh-direct) SSH_DIRECT=1; shift ;;
    -h|--help) usage; exit 0 ;;
    --) shift; CMD=("$@"); break ;;
    -*) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
    *) CMD=("$@"); break ;;
  esac
done

SCRIPT="$(readlink -f "${BASH_SOURCE[0]}")"

# Change directory only in the outer process; the inner namespace process
# inherits the resulting cwd, so it must not cd a second time.
if [ "$INNER" -ne 1 ] && [ -n "$WORKDIR" ]; then
  if [ ! -d "$WORKDIR" ]; then
    echo "error: --workdir '$WORKDIR' is not a directory" >&2
    exit 2
  fi
  cd "$WORKDIR"
fi

if [ "${#CMD[@]}" -eq 0 ]; then
  if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    CMD=(git push)
  else
    echo "error: no command given (default 'git push' only applies inside a git repository); pass -- <command...>" >&2
    usage >&2
    exit 2
  fi
fi

if [ "$INNER" -ne 1 ]; then
  if [ -z "$VPN_CONNECT" ]; then
    echo "error: --vpn-connect is required" >&2
    usage >&2
    exit 2
  fi
  if [ -n "$VPN_PASS_FILE" ]; then
    case "$VPN_PASS_FILE" in
      /*) ;;
      *) echo "error: --vpn-pass-file must be an absolute path" >&2; exit 2 ;;
    esac
    if [ ! -r "$VPN_PASS_FILE" ]; then
      echo "error: VPN password file '$VPN_PASS_FILE' is not readable" >&2
      exit 2
    fi
    case "$VPN_PASS_ENV" in
      ''|[0-9]*|*[!A-Za-z0-9_]*)
        echo "error: invalid --vpn-pass-env '$VPN_PASS_ENV' (must be a shell identifier)" >&2
        exit 2 ;;
    esac
    perm="$(stat -c '%a' "$VPN_PASS_FILE" 2>/dev/null || echo '?')"
    case "$perm" in
      400|600) ;;
      *) echo "warning: VPN password file permission is $perm; recommend chmod 600" >&2 ;;
    esac
  fi
  for cmd in unshare slirp4netns; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
      echo "error: '$cmd' not found (install slirp4netns / iproute2)" >&2
      exit 2
    fi
  done

  backup="$(mktemp)"
  cp -a /etc/resolv.conf "$backup"
  child=""
  slirp=""
  cleanup_outer() {
    trap - EXIT INT TERM
    if [ -n "$slirp" ] && kill -0 "$slirp" 2>/dev/null; then
      kill "$slirp" 2>/dev/null || true
      wait "$slirp" 2>/dev/null || true
    fi
    if [ -n "$child" ] && kill -0 "$child" 2>/dev/null; then
      kill "$child" 2>/dev/null || true
      wait "$child" 2>/dev/null || true
    fi
    if [ -f "$backup" ]; then
      # Restore the pre-VPN file and drop any UniVPN DNS block left by the client.
      if awk '
        /^#UniVPN DNS Begin/ {skip=1; next}
        /^#UniVPN DNS End/   {skip=0; next}
        !skip {print}
      ' "$backup" > "$backup.clean" 2>/dev/null && [ -s "$backup.clean" ]; then
        cat "$backup.clean" > /etc/resolv.conf 2>/dev/null || true
      else
        cat "$backup" > /etc/resolv.conf 2>/dev/null || true
      fi
      rm -f "$backup.clean" "$backup"
    fi
  }
  trap cleanup_outer EXIT INT TERM

  unshare -Urn bash "$SCRIPT" --inner "${ORIG_ARGS[@]}" &
  child=$!

  # Wait for the child's user namespace to appear before attaching slirp.
  for _ in $(seq 1 50); do
    [ -e "/proc/$child/ns/user" ] && break
    sleep 0.2
  done
  if ! kill -0 "$child" 2>/dev/null; then
    set +e
    wait "$child"
    rc=$?
    set -e
    exit "$rc"
  fi

  sleep 1
  slirp4netns --configure --mtu=65520 --disable-host-loopback \
    --userns-path="/proc/$child/ns/user" "$child" "$SLIRP_IFACE" &
  slirp=$!

  set +e
  wait "$child"
  rc=$?
  set -e
  exit "$rc"
fi

# ---- inner mode (inside the new netns) ----
for _ in $(seq 1 $((WAIT_SEC * 2))); do
  ip link show "$SLIRP_IFACE" >/dev/null 2>&1 && break
  sleep 0.5
done
if ! ip link show "$SLIRP_IFACE" >/dev/null 2>&1; then
  echo "error: TAP interface '$SLIRP_IFACE' was not configured by slirp4netns" >&2
  exit 1
fi

cleanup_inner() {
  trap - EXIT INT TERM
  if [ -n "$VPN_DISCONNECT" ]; then
    timeout 10 bash -c "$VPN_DISCONNECT" >/dev/null 2>&1 || true
  fi
  if [ -n "$VPN_CLEANUP" ]; then
    timeout 10 bash -c "$VPN_CLEANUP" >/dev/null 2>&1 || true
  fi
}
trap cleanup_inner EXIT INT TERM

if [ -n "$VPN_PASS_FILE" ]; then
  if [ ! -r "$VPN_PASS_FILE" ]; then
    echo "error: VPN password file '$VPN_PASS_FILE' is not readable" >&2
    exit 1
  fi
  pass_value="$(<"$VPN_PASS_FILE")"
  if [ -z "$pass_value" ]; then
    echo "error: VPN password file '$VPN_PASS_FILE' is empty" >&2
    exit 1
  fi
  export "${VPN_PASS_ENV}=${pass_value}"
  unset pass_value
fi

echo "== vpn connect ==" >&2
bash -c "$VPN_CONNECT"

if [ -n "$VPN_IFACE" ] && ! ip link show "$VPN_IFACE" >/dev/null 2>&1; then
  echo "error: VPN interface '$VPN_IFACE' was not created" >&2
  exit 1
fi

if [ -n "$VPN_DNS" ]; then
  printf 'nameserver %s\n' "$VPN_DNS" > /etc/resolv.conf
fi

if [ "$SSH_DIRECT" = "1" ]; then
  export GIT_SSH_COMMAND="ssh -o ProxyCommand=none -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=30 -o ServerAliveCountMax=6"
fi

echo "== run (cwd=$PWD): ${CMD[*]} ==" >&2
set +e
"${CMD[@]}"
rc=$?
set -e
exit "$rc"
