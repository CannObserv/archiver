#!/usr/bin/env bash
# Deploy archiver: build a release from a pushed main commit, rehearse its
# migration, migrate, switch, verify (archiver#330;
# docs/plans/2026-10-09-330-deploy-releases-design.md, D1-D12).
#
#   scripts/deploy.sh [<ref>]            <ref> on origin/main, once its CI passed
#   scripts/deploy.sh --skip-ci [<ref>]  without asking CI: an emergency, logged
#
# <ref> defaults to origin/main. A rollback is a deploy of the previous build.
#
# Ported from CannObserv/status's scripts/deploy.sh (R1-R13, #11, #14, #18),
# with processor's corrections (a copied venv on the system interpreter) and
# archiver's deltas: one target, `live`, with archiver_dev as the migration's
# rehearsal (D2); co-core from the co-pypi index at build time (D10, #498);
# every unit's entry point imported before the release is finished (D11); verification by
# /health's build_id, the schema check and a forced bus-health pass (D3, D4);
# and a failed first deploy puts back the checkout-backed units it replaced.
#
# On 2026-10-08 a feature branch checked out in /home/exedev/archiver failed
# the follower timer twice: every unit ran that checkout. Now each runs
# /srv/archiver/live, a symlink into releases/<build>: a read-only `git
# archive` of one pushed commit, with its own venv. Nothing done in a checkout
# reaches a unit until this script puts it there.
#
# In order: CI gate; build (or reuse) the release; rehearse the migration on
# archiver_dev; migrate archiver (skipped when the database is ahead: a
# rollback, D3), re-applying the read role's grants after each (#348); switch
# `live` (rename(2), atomic); install the units that differ; restart archiver;
# force one bus-health pass; verify /health names the build and the schema
# can serve. On failure, switch back, units too, restart, and prove the old
# build. The migration stays (expand-only).
#
# Runs as exedev and builds as exedev; the units run as archiver (archiver#339),
# which owns nothing in a release. Root owns the deploy root, releases/ and every
# finished release, so the link too (status#14): sudo for every write under the
# root, for systemctl, for unit files, and to read .env, which is root's alone.
# Exits 0 when live verified, 4 when live is left on a build that did not
# answer, 1 otherwise.
set -euo pipefail

ROOT="${ARCHIVER_DEPLOY_ROOT:-/srv/archiver}"
ENV_DIR="${ARCHIVER_DEPLOY_ENV_DIR:-/etc/archiver}"
KEEP="${ARCHIVER_DEPLOY_KEEP:-5}"
# archiver.service's default TimeoutStopSec (90 s) plus a start (processor point 8).
VERIFY_SECONDS="${ARCHIVER_DEPLOY_VERIFY_SECONDS:-120}"
# Past archiver-bus-health.service's TimeoutStartSec=60: a pass still running is stuck.
PROBE_WAIT_SECONDS="${ARCHIVER_DEPLOY_PROBE_WAIT_SECONDS:-90}"
CI_WAIT_SECONDS="${ARCHIVER_DEPLOY_CI_WAIT_SECONDS:-600}"
CI_POLL_SECONDS="${ARCHIVER_DEPLOY_CI_POLL_SECONDS:-30}"
# The interpreter every release venv is built on: never a uv-managed one under
# /home (processor point 2).
PYTHON="${ARCHIVER_DEPLOY_PYTHON:-/usr/bin/python3.12}"
# The jobs a run must have; tests/deploy holds ci.yml to them, and
# scripts/ci_tested.sh's REQUIRED_JOBS to them. Every job a run lists must pass
# too, named here or not (status CR 6), except in a push run merge-check
# skipped, which passes on its PR run's evidence instead (#460).
CI_JOBS=(lint test)
SKIP_JOB=merge-check
GITHUB_API="https://api.github.com/repos/CannObserv/archiver"
ETC="${ARCHIVER_DEPLOY_ETC:-/etc}"
UNIT_DIR="$ETC/systemd/system"
API=archiver
PROBE=archiver-bus-health.service
HEALTH_URL="http://127.0.0.1:8000/health"
# Where every unit runs from: the link, never a checkout.
UNIT_ROOT=/srv/archiver/live
# deploy/<file>=<path under /etc>, as deploy/README.md installs each. Compared
# after a deploy, never installed: installing one means sysctl --system, a slice
# reload or a Postgres restart, by hand.
HOST_CONFIGS=(
  "99-archiver-memory.conf=sysctl.d/99-archiver-memory.conf"
  "apt-preferences.d/nodesource.pref=apt/preferences.d/nodesource.pref"
  "apt-preferences.d/tailscale.pref=apt/preferences.d/tailscale.pref"
  "needrestart.conf.d/archiver.conf=needrestart/conf.d/archiver.conf"
  "postgresql/16/main/environment=postgresql/16/main/environment"
  "postgresql@16-main.service.d/10-memory.conf=systemd/system/postgresql@16-main.service.d/10-memory.conf"
  "system-postgresql.slice.d/10-memory-protection.conf=systemd/system/system-postgresql.slice.d/10-memory-protection.conf"
  "system.slice.d/10-memory-protection.conf=systemd/system/system.slice.d/10-memory-protection.conf"
  "tailscaled.service.d/10-oom.conf=systemd/system/tailscaled.service.d/10-oom.conf"
)
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

note() { echo "deploy: $*" >&2; }
die() {
  note "$*"
  exit 1
}
dead() {
  note "$*"
  exit 4
}
journal() { logger -t archiver-deploy "$*" || true; }

usage() { sed -n '6,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

skip_ci=0
ref=""
while (($#)); do
  case "$1" in
    --skip-ci) skip_ci=1 ;;
    -h | --help)
      usage
      exit 0
      ;;
    -*) die "unknown flag $1 (see --help)" ;;
    *)
      [[ -z "$ref" ]] || die "one ref at a time"
      ref="$1"
      ;;
  esac
  shift
done
ref="${ref:-origin/main}"

# Only the env files decide which database and which credential: a shell that
# sourced /etc/archiver/.env or the repo .env must change nothing (status CR 5).
unset ARCHIVER_DATABASE_URL DATABASE_URL ARCHIVER_DEV_DATABASE_URL \
  ARCHIVER_ALLOW_PRODUCTION_DB GOOGLE_APPLICATION_CREDENTIALS \
  ARCHIVER_CO_PYPI_KEY UV_INDEX_CO_PYPI_USERNAME UV_INDEX_CO_PYPI_PASSWORD
# Nor where uv resolves, or which host it trusts: the lock names every source,
# and the co-pypi wrapper passes every UV_* variable on (#498 CR 4).
unset UV_INDEX UV_DEFAULT_INDEX UV_INDEX_URL UV_EXTRA_INDEX_URL UV_FIND_LINKS \
  UV_INSECURE_HOST UV_INDEX_STRATEGY UV_KEYRING_PROVIDER UV_CONFIG_FILE
# The CI gate asks GitHub with DEPLOY_GITHUB_TOKEN, else GH_TOKEN (an agent
# shell's, from gh-env.sh), else anonymously (#672). Held unexported: nothing
# the deploy runs inherits a GitHub token, and the gate sends it from a file.
github_token="${DEPLOY_GITHUB_TOKEN:-}" github_var=DEPLOY_GITHUB_TOKEN
[[ -n "$github_token" ]] || github_token="${GH_TOKEN:-}" github_var=GH_TOKEN
[[ -n "$github_token" ]] || github_var=""
# A token is [A-Za-z0-9_]: a stray CR or newline (a .env edited elsewhere) would
# corrupt the header and read as a 401. The variable is named, never its value.
[[ -z "$github_token" || "$github_token" =~ ^[A-Za-z0-9_]+$ ]] ||
  die "$github_var is not a GitHub token (a character outside [A-Za-z0-9_]: a stray CR" \
    "or newline?). Fix it, or unset DEPLOY_GITHUB_TOKEN and GH_TOKEN to ask anonymously"
github_mode="${github_var:+authenticated ($github_var)}"
github_mode="${github_mode:-anonymous}"
export -n github_token github_var github_mode
unset DEPLOY_GITHUB_TOKEN GH_TOKEN GITHUB_TOKEN CI_TESTED_TOKEN

[[ "$(id -u)" -eq 0 ]] && die "run as exedev, not root; the script sudoes where it needs to"

git -C "$SRC" rev-parse --git-dir >/dev/null 2>&1 ||
  die "run from a checkout (/home/exedev/archiver/scripts/deploy.sh); $SRC is not one"

[[ -d "$ROOT" ]] || die "$ROOT does not exist. Once: sudo install -d -m 755 $ROOT"

roots_alone() { # <dir>
  [[ ! -L "$1" ]] || die "$1 is a link; it must be the directory itself (status#14)"
  [[ "$(stat -c %u -- "$1")" == 0 ]] ||
    die "$1 is not root's, so exedev can change what the units run (status#14)." \
      "Once: sudo chown root:root $1 (docs/DEPLOYMENT.md § Releases)"
  [[ -z "$(find "$1" -maxdepth 0 -perm /022)" ]] ||
    die "$1 is writable by more than root (status#14). Once: sudo chmod 755 $1"
}
roots_alone "$ROOT"
[[ ! -e "$ROOT/releases" && ! -L "$ROOT/releases" ]] || roots_alone "$ROOT/releases"

exec 9<"$ROOT"
flock -n 9 || die "another deploy is running (it holds the lock on $ROOT)"

backup="$(mktemp -d "${TMPDIR:-/tmp}/archiver-deploy.XXXXXX")"
trap 'rm -rf "$backup" || :' EXIT

# The token as a header curl reads from a file (-H @file), exedev's alone and
# gone with $backup: never on a command line, where any user can read it (#620).
github_auth=""
if [[ -n "$github_token" ]]; then
  github_auth="$backup/github-auth"
  (umask 077 && printf 'Authorization: Bearer %s\n' "$github_token" >"$github_auth")
fi

# .env is what the units read, root:root 0600: systemd reads it before it drops
# to the units' user, and exedev reads it only through sudo (archiver#339).
# dev.env names the rehearsal database (D2); deploy.env names the co-pypi
# reader's key, which no unit needs (D10, #498). Both stay exedev's to read. Every sudo here is
# -n (#457): .skills/deploy_command runs this with no terminal, so a sudo that
# needs a password fails at once, by name, never at a prompt.
read_env() { # <file>
  if [[ "$1" == .env ]]; then sudo -n cat "$ENV_DIR/$1"; else cat "$ENV_DIR/$1"; fi
}
# Only that it is there: nothing runs as root before the CI gate.
[[ -f "$ENV_DIR/.env" ]] || die "$ENV_DIR/.env is missing (docs/DEPLOYMENT.md § Releases)"
for name in dev.env deploy.env; do
  [[ -r "$ENV_DIR/$name" ]] || die "$ENV_DIR/$name is missing or unreadable (docs/DEPLOYMENT.md § Releases)"
done

# One variable from one env file, or nothing: never the caller's shell, which
# may have sourced another file (status CR 5).
env_value() { # <file> <name>
  (
    local text
    # Said here, or a sudo that cannot read .env reads as a missing variable.
    text="$(read_env "$1")" || { note "cannot read $ENV_DIR/$1"; exit 1; }
    unset "$2"
    set -a
    # shellcheck disable=SC1090
    . <(printf '%s\n' "$text")
    printf '%s' "${!2:-}"
  )
}

# --- which commit ----------------------------------------------------------

git -C "$SRC" fetch --quiet --prune origin

# The deploy logic is reviewed code too (CR 10). What goes live must be on
# origin/main, and so must the script deciding how it goes live: run from a
# branch, or with an uncommitted edit, it would put unreviewed logic between
# production and every check below. Byte-for-byte, so nothing slips past.
git -C "$SRC" cat-file -e origin/main:scripts/deploy.sh 2>/dev/null ||
  die "origin/main has no scripts/deploy.sh, so this copy is not reviewed logic; nothing was built"
cmp -s <(git -C "$SRC" show origin/main:scripts/deploy.sh) "${BASH_SOURCE[0]}" ||
  die "${BASH_SOURCE[0]} differs from origin/main's scripts/deploy.sh: only merged deploy logic" \
    "deploys. From the checkout: git switch main && git pull --ff-only, then run it again."
sha="$(git -C "$SRC" rev-parse --verify --quiet "${ref}^{commit}")" || die "cannot resolve $ref"
git -C "$SRC" merge-base --is-ancestor "$sha" origin/main ||
  die "$ref ($sha) is not on origin/main; only a pushed main commit goes live"
build="$(git -C "$SRC" rev-parse --short=12 "$sha")"
release="$ROOT/releases/$build"

# A commit from before releases cannot run as one (CR 14): its units run the
# checkout, and its /health cannot name a release. Deployed, it would put
# production on whatever the checkout holds until verification failed, as it
# always would. Both marks are needed for any deploy to verify.
predates_releases() {
  local unit
  git -C "$SRC" cat-file -e "$sha:src/core/build.py" 2>/dev/null || return 0
  while read -r unit; do
    [[ "$unit" == *.service ]] || continue
    # awk reads to the end: no SIGPIPE for pipefail to mistake for an answer.
    git -C "$SRC" show "$sha:$unit" | awk -v want="WorkingDirectory=$UNIT_ROOT" \
      '/^WorkingDirectory=/ && $0 != want { bad = 1 } END { exit !bad }' && return 0
  done < <(git -C "$SRC" ls-tree --name-only "$sha" deploy/)
  return 1
}
! predates_releases ||
  die "$build predates releases (archiver#330): its units run the checkout and its /health cannot" \
    "name a release, so it would fail verification after running the checkout. Nothing was built." \
    "For older code, revert it on main and deploy that."

# Each unit's User= and Group= must exist here, or the unit fails at its next
# start, after the switch (archiver#339). The host's, not the release's: asked
# of the commit on every deploy, a reused release too, and before CI or a build.
unit_identities() {
  local unit
  while read -r unit; do
    [[ "$unit" == *.service ]] || continue
    git -C "$SRC" show "$sha:$unit" |
      sed -nE 's/^[[:space:]]*(User|Group)[[:space:]]*=[[:space:]]*([^[:space:]]+)[[:space:]]*$/\1 \2/p'
  done < <(git -C "$SRC" ls-tree --name-only "$sha" deploy/) | sort -u
}
while read -r kind name; do
  [[ -n "$name" ]] || continue
  if [[ "$kind" == User ]]; then
    getent passwd "$name" >/dev/null ||
      die "a unit runs as user $name, which this host lacks. Once: sudo useradd --system" \
        "--no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin $name" \
        "(docs/DEPLOYMENT.md § The service user); nothing was built, nothing switched"
  else
    getent group "$name" >/dev/null ||
      die "a unit runs as group $name, which this host lacks: sudo useradd creates it" \
        "(docs/DEPLOYMENT.md § The service user); nothing was built, nothing switched"
  fi
done < <(unit_identities)

# Each credential a unit loads with no SetCredential= fallback must be here too,
# or that unit's start fails (243/CREDENTIALS) after the switch, and the switch
# back costs a second restart (archiver#368: notifier.key goes in before the
# deploy that adds it). A size, never a read: stat needs no sudo, so this stays
# before the CI gate. A path under /etc/archiver/ is looked for in $ENV_DIR.
unit_credentials() {
  local unit text name path
  while read -r unit; do
    [[ "$unit" == *.service ]] || continue
    text="$(git -C "$SRC" show "$sha:$unit")"
    while read -r name path; do
      grep -qE "^[[:space:]]*SetCredential[[:space:]]*=[[:space:]]*${name}:" <<<"$text" ||
        echo "${unit#deploy/} $path"
    done < <(sed -nE 's/^[[:space:]]*LoadCredential[[:space:]]*=[[:space:]]*([^:[:space:]]+):([^[:space:]]+)[[:space:]]*$/\1 \2/p' <<<"$text")
  done < <(git -C "$SRC" ls-tree --name-only "$sha" deploy/)
}
while read -r unit path; do
  [[ -n "$path" ]] || continue
  [[ -s "${path/#\/etc\/archiver\//$ENV_DIR/}" ]] ||
    die "$unit loads the credential $path, with no fallback, and this host lacks it or it is" \
      "empty: the start would fail after the switch. Install it first (root:root 0600; for" \
      "notifier.key, docs/NOTIFICATIONS.md § The credential); nothing was built, nothing switched"
done < <(unit_credentials)

# --- CI (status#11) --------------------------------------------------------

# Authenticated when the deploy has a token (#672): 5,000 requests an hour, the
# token's own. A deploy makes 2 (22 waiting the full 600 s), 4 for a push run
# merge-check skipped, and at most 6 (#460). Anonymous is the fallback, and its
# 60 an hour are not this host's: GitHub counts them against exe.dev's outbound
# address, which other VMs share. On 2026-12-16 #671's deploy found them spent
# (32.185.164.108, 0/60) after 2 polls of its own.
github() { # <path>
  local out args=(-sS --fail-with-body --max-time 10 -H 'Accept: application/vnd.github+json')
  [[ -z "$github_auth" ]] || args+=(-H "@$github_auth")
  if out="$(curl "${args[@]}" "$GITHUB_API/$1")"; then
    jq -e 'type == "object"' <<<"$out" >/dev/null 2>&1 ||
      die "GitHub's answer about $build's CI is not the JSON expected; nothing was built." \
        "Deploy again later, or pass --skip-ci."
    printf '%s\n' "$out"
    return
  fi
  out="$(jq -r '.message // empty' <<<"$out" 2>/dev/null)" || out=""
  local how
  if [[ -z "$github_auth" ]]; then
    how="anonymous requests share exe.dev's 60 an hour: deploy again with DEPLOY_GITHUB_TOKEN"
    how+=" (Actions: read) or GH_TOKEN set, or later. --skip-ci is for an emergency, not this"
  else
    how="deploy again later, or pass --skip-ci. A 401 or 403 is the token itself (expired,"
    how+=" revoked, or no Actions: read): replace $github_var, or unset DEPLOY_GITHUB_TOKEN and"
    how+=" GH_TOKEN to ask anonymously"
  fi
  die "GitHub ($github_mode) did not answer about $build's CI.${out:+ GitHub says: $out}" \
    "Nothing was built; $how."
}

push_run() {
  jq -c --arg sha "$sha" '[.workflow_runs[]
    | select(.head_sha == $sha and .event == "push" and .head_branch == "main")]
    | max_by(.created_at) // empty' ||
    die "GitHub's answer about $build's CI runs is not the JSON expected; nothing was built." \
      "Deploy again later, or pass --skip-ci."
}

finished_run() {
  local deadline=$((SECONDS + CI_WAIT_SECONDS)) tip run state url left
  tip="$(git -C "$SRC" rev-parse origin/main)"
  while :; do
    run="$(github "actions/workflows/ci.yml/runs?head_sha=$sha&event=push&branch=main&per_page=100" | push_run)" ||
      exit 1
    left=$((deadline - SECONDS))
    if [[ -z "$run" && "$sha" != "$tip" ]]; then
      die "no CI run for $build as a push to main. GitHub runs CI on the newest commit of each push" \
        "only: deploy that one, or pass --skip-ci. Pushed in the last minute, with another push" \
        "after it? Its run may not be listed yet: deploy again shortly. Nothing was built."
    elif [[ -z "$run" ]]; then
      state="not queued yet" url=""
      ((left > 0)) ||
        die "no CI run for $build after ${CI_WAIT_SECONDS}s ([skip ci]?). Pass --skip-ci to deploy it" \
          "anyway. Nothing was built."
    else
      state="$(jq -r .status <<<"$run")"
      url="$(jq -r .html_url <<<"$run")"
      [[ "$state" == completed ]] && {
        printf '%s\n' "$run"
        return
      }
      ((left > 0)) ||
        die "CI for $build is still $state after ${CI_WAIT_SECONDS}s. Nothing was built; deploy again" \
          "when it finishes. Run: $url"
    fi
    note "waiting for CI on $build ($state)${url:+: $url}"
    sleep $((left < CI_POLL_SECONDS ? left : CI_POLL_SECONDS))
  done
}

# A push run merge-check skipped (#460): it concluded success, merge-check
# passed, and every other job was skipped. Anything else is judged job by job.
skipped_run() { # <run> <jobs>
  [[ "$(jq -r .conclusion <<<"$1")" == success ]] &&
    jq -e --arg skip "$SKIP_JOB" '(.jobs | length) > 1
      and any(.jobs[]; .name == $skip and .conclusion == "success")
      and all(.jobs[]; .name == $skip or .conclusion == "skipped")' <<<"$2" >/dev/null 2>&1
}

# The evidence for a skipped run: the rule merge-check applied, re-applied now
# and never taken on merge-check's word. origin/main's copy, as with this
# script (CR 10), asked as every call here is: the token, if any, goes in as
# CI_TESTED_TOKEN, an assignment (never argv), which the rule sends from a file.
tested_evidence() { # <push run url>
  local rule evidence code=0
  rule="$(git -C "$SRC" show origin/main:scripts/ci_tested.sh 2>/dev/null)" ||
    die "merge-check skipped $build's jobs, and origin/main has no scripts/ci_tested.sh to check" \
      "why. Nothing was built; pass --skip-ci. Run: $1"
  evidence="$(cd "$SRC" && CI_TESTED_TOKEN="$github_token" bash -c "$rule" ci_tested "$sha")" || code=$?
  case "$code" in
    0) printf '%s\n' "$evidence" ;;
    1) die "CI did not pass for $build: merge-check skipped its jobs, and no passing pull_request" \
      "run tested its tree (above). Nothing was built. \"Re-run all jobs\" on the run: merge-check" \
      "decides again and, with no evidence, runs every job. A rollback whose PR run GitHub no" \
      "longer lists: --skip-ci, saying why. Run: $1" ;;
    *) die "GitHub gave no usable answer about the pull_request run that tested $build (above)." \
      "Nothing was built; deploy again later, or pass --skip-ci. Run: $1" ;;
  esac
}

ci_gate() {
  local run url conclusion jobs problems evidence
  run="$(finished_run)" || exit 1
  url="$(jq -r .html_url <<<"$run")"
  conclusion="$(jq -r '.conclusion // "nothing"' <<<"$run")"
  jobs="$(github "actions/runs/$(jq -r .id <<<"$run")/jobs?per_page=100")" || exit 1
  if skipped_run "$run" "$jobs"; then
    evidence="$(tested_evidence "$url")" || exit 1
    evidence="$(jq -r '"\(.html_url) (tree \(.tree[:12]))"' <<<"$evidence")"
    note "CI passed for $build on $evidence; merge-check skipped its push run: $url (GitHub: $github_mode)"
    journal "live: CI passed for $build on $evidence; merge-check skipped its push run ($url); GitHub: $github_mode"
    return
  fi
  problems="$(jq -r --arg required "${CI_JOBS[*]}" '[
      (.jobs[] | select(.conclusion != "success") | "\(.name) (\(.conclusion // .status))"),
      (($required | split(" "))[] as $name | select(any(.jobs[]; .name == $name) | not)
        | "\($name) (not in the run)")
    ] | join(", ")' <<<"$jobs")" ||
    die "GitHub's answer about $build's CI jobs is not the JSON expected; nothing was built." \
      "Deploy again later, or pass --skip-ci."
  [[ "$conclusion" == success ]] || problems="run concluded $conclusion${problems:+; $problems}"
  local remedy="fix it on main"
  [[ "$conclusion" == cancelled ]] && remedy="re-run it from its page (a re-run counts), or deploy a newer commit"
  [[ -z "$problems" ]] || die "CI did not pass for $build: $problems. Nothing was built; $remedy. Run: $url"
  note "CI passed for $build: $url (GitHub: $github_mode)"
  journal "live: CI passed for $build ($url); GitHub: $github_mode"
}

if ((skip_ci)); then
  note "live: not asking CI about $build (--skip-ci)"
  journal "live: CI not checked for $build (--skip-ci)"
else
  ci_gate
fi

# --- the release -----------------------------------------------------------

# Commands inside the release run exactly what was built (R5).
in_release() { (cd "$release" && uv run --frozen --no-sync "$@"); }

# The modules each unit's ExecStart runs: `python -m <mod>` or `uvicorn <mod>:<app>`.
entry_modules() {
  local unit
  for unit in "$release"/deploy/*.service; do
    [[ -f "$unit" ]] || continue
    grep -h '^ExecStart=' "$unit" | grep -oE '(-m |uvicorn )[A-Za-z_][A-Za-z0-9_.]*' |
      sed -E 's/^(-m |uvicorn )//' || true
  done | sort -u
}

# The executables each unit runs from inside the release, as release-relative
# paths: units name the production path, $UNIT_ROOT/... (CR 7). A unit that
# pins its release (#594) runs /bin/sh, which execs .venv/bin/<its $0> under
# WorkingDirectory=: that program is the one the release must hold.
RELEASE_EXEC="/bin/sh -c 'exec \"\$\$(pwd -P)/.venv/bin/\$\$0\" \"\$\$@\"' "
entry_paths() {
  local unit line first
  for unit in "$release"/deploy/*.service; do
    [[ -f "$unit" ]] || continue
    while IFS= read -r line; do
      line="$(sed -E 's/^Exec[A-Za-z]*=[-+@!:]*//' <<<"$line")"
      if [[ "$line" == "$RELEASE_EXEC"* ]]; then
        line="${line#"$RELEASE_EXEC"}"
        echo ".venv/bin/${line%% *}"
      else
        first="${line%% *}"
        [[ "$first" != "$UNIT_ROOT/"* ]] || echo "${first#"$UNIT_ROOT/"}"
      fi
    done < <(grep -hE '^Exec[A-Za-z]*=' "$unit" || true)
  done | sort -u
}

build_release() {
  local creds modules heads path
  [[ ! -e "$release" ]] || sudo -n rm -rf "$release"
  note "building $build"
  [[ -d "$ROOT/releases" ]] || sudo -n install -d -m 755 "$ROOT/releases" ||
    die "cannot make $ROOT/releases; nothing switched"
  # Built where it runs: a uv venv embeds its absolute path in its scripts.
  sudo -n install -d -m 755 -o "$(id -un)" -g "$(id -gn)" "$release" ||
    die "cannot make releases/$build for $(id -un) to build in; nothing switched"
  git -C "$SRC" archive "$sha" | tar -x -C "$release"
  # D10, #498: co-core comes from the co-pypi index, each file held to the
  # lock's sha256 by --locked. The release's own wrapper mints the reader's
  # token for this one uv, from the key deploy.env names and nothing else; the
  # token is never in argv, a file or the journal (scripts/co_pypi_token.py).
  # A pre-#498 commit has no wrapper, and its lock names a .wheelhouse.
  [[ -f "$release/scripts/co-pypi.sh" ]] ||
    die "$build has no scripts/co-pypi.sh (a commit before #498); nothing switched"
  creds="$(env_value deploy.env GOOGLE_APPLICATION_CREDENTIALS)"
  [[ -n "$creds" ]] || die "no GOOGLE_APPLICATION_CREDENTIALS in $ENV_DIR/deploy.env; nothing switched"
  # Copied, not hardlinked to the uv cache: the chown below would reach the
  # cache's inodes (processor CR 11, status#14).
  (cd "$release" && env -u UV_PROJECT_ENVIRONMENT -u VIRTUAL_ENV \
    ARCHIVER_CO_PYPI_KEY="$creds" UV_PYTHON_DOWNLOADS=never \
    bash scripts/co-pypi.sh uv sync --locked --no-dev --compile-bytecode \
    --link-mode copy --python "$PYTHON" --quiet) ||
    die "uv sync failed for $build; nothing switched"
  heads="$(in_release alembic heads | grep -c .)" || true
  [[ "$heads" == 1 ]] || die "$build has $heads Alembic heads, not 1; nothing switched"
  # D11: a unit naming a module this release lacks fails at its next start,
  # which for a timer is minutes away (2026-10-08). Find out now.
  mapfile -t modules < <(entry_modules)
  if ((${#modules[@]})); then
    in_release python -c 'import importlib, sys; [importlib.import_module(m) for m in sys.argv[1:]]' \
      "${modules[@]}" ||
      die "a unit's entry point does not import from $build (${modules[*]}); nothing switched"
  fi
  while read -r path; do
    [[ -z "$path" || -x "$release/$path" ]] ||
      die "a unit runs $UNIT_ROOT/$path, which $build lacks or cannot execute; nothing switched"
  done < <(entry_paths)
  # --compile-bytecode covers site-packages only; src/ is the editable project.
  # Compiled now, while it can be written: a read-only release would recompile
  # it in memory on every start (CR 1).
  in_release python -m compileall -q src scripts alembic >/dev/null ||
    die "compileall failed for $build; nothing switched"
  chmod -R a-w "$release" || die "cannot make $build read-only; nothing switched"
  sudo -n chown -R root:root "$release" || die "cannot hand $build to root; nothing switched"
  # REVISION last, by root: a release without one is an interrupted build (R4).
  { echo "$build" | sudo -n tee "$release/REVISION" >/dev/null && sudo -n chmod 444 "$release/REVISION"; } ||
    die "cannot write $build's REVISION; nothing switched"
}

release_of() { # <link>: the build it names, by its last component (status CR 28)
  local link
  link="$(readlink "$ROOT/$1" 2>/dev/null)" || return 0
  basename "$link"
}

unusable() {
  local out
  if [[ ! -e "$release" ]]; then
    echo "not built"
  elif [[ ! -f "$release/REVISION" ]]; then
    echo "an interrupted build"
  elif [[ "$(stat -c %u -- "$release")" != 0 ]]; then
    echo "not root's (status#14)"
  elif ! out="$(in_release python -c 'import fastapi, sqlalchemy, alembic, co_core' 2>&1)"; then
    echo "a venv that no longer runs (${out:-no output})"
  fi
}

# The release live runs is never rebuilt in place: that pulls the code out
# from under the running API, unverified (status CR 15, CR 27, CR 32).
why="$(unusable)"
if [[ -z "$why" ]]; then
  note "reusing release $build"
else
  [[ "$(release_of live)" != "$build" || "$why" == "not built" ]] ||
    die "release $build is $why, and live runs it. Deploy another build first; this one is then rebuilt."
  [[ "$why" == "not built" ]] || note "release $build is $why; rebuilding"
  build_release
fi
sudo -n touch "$release" # prune by last deploy, not first build

# --- the databases ---------------------------------------------------------

# Runs in the release against one database. Only live carries the production
# opt-in (src/core/db_safety.py); the rehearsal never inherits it.
against() { # <live|rehearsal> <command...>
  local target="$1" url
  shift
  if [[ "$target" == live ]]; then
    url="$(env_value .env ARCHIVER_DATABASE_URL)"
  else
    url="$(env_value dev.env ARCHIVER_DEV_DATABASE_URL)"
  fi
  [[ -n "$url" ]] || die "no database URL for the $target in $ENV_DIR; nothing switched"
  (
    unset DATABASE_URL ARCHIVER_ALLOW_PRODUCTION_DB
    export ARCHIVER_DATABASE_URL="$url"
    [[ "$target" != live ]] || export ARCHIVER_ALLOW_PRODUCTION_DB=1
    in_release "$@"
  )
}

migrate() { # <live|rehearsal>
  local target="$1" out state rc=0
  out="$(against "$target" python -m src.core.schema_state)" || rc=$?
  state="${out%% *}"
  # Only a state the check printed: a refusal or a crash says nothing about
  # the schema and must never become an upgrade (status CR 1).
  case "$rc:$state" in
    0:current | 3:behind | 3:unmigrated) ;;
    0:ahead)
      if [[ "$target" == live ]]; then
        note "live: database is ahead of $build; not migrating. Expected for a rollback."
      else
        # Two causes, one remedy each (CR 16): a newer build's rehearsal left it
        # there, or a worktree's dev_server.sh migrated it to a branch head.
        note "rehearsal: archiver_dev is ahead of $build, so it rehearses nothing. In a rollback" \
          "that is the newer build's migration: nothing to do. Otherwise it holds a branch" \
          "migration that never merged (dev_server.sh from a worktree): downgrade it."
      fi
      return
      ;;
    *) die "$target: cannot read the schema state (exit $rc); nothing switched" ;;
  esac
  against "$target" alembic upgrade head || die "$target: migration failed; nothing switched"
}

# The read role's grants (archiver#348), after every migration and as the
# tables' owner: a migration that recreates a restricted table leaves it whole-
# table readable through the default privileges until this runs. A build from
# before them has none to apply; a host without the role is a no-op inside it.
# Nor does a rollback (CR 6): the older set grants SELECT on every table and
# narrows only what that build knew, so a table or column a newer build withheld
# would reopen. The newer build's grants already fit a schema at least as new.
grant_readers() { # <live|rehearsal>
  [[ -f "$release/src/core/reader_grants.py" ]] || return 0
  if [[ -n "$previous" && "$previous" != "$build" ]] &&
    git -C "$SRC" merge-base --is-ancestor "$sha" "$previous" 2>/dev/null; then
    note "$1: a rollback from $previous; its read-role grants stay, $build's are not applied"
    return 0
  fi
  against "$1" python -m src.core.reader_grants ||
    die "$1: the read role's grants failed; nothing switched"
}

# --- units (status#18) -----------------------------------------------------

units_of_release() {
  local path
  for path in "$release"/deploy/*.service "$release"/deploy/*.timer; do
    [[ -f "$path" ]] && basename "$path"
  done
  return 0
}

# The release's timer that starts service $1: its Unit=, else the timer of the same name.
# Whitespace around the line, key and value is stripped, as systemd does.
timer_of() {
  local path unit
  for path in "$release"/deploy/*.timer; do
    [[ -f "$path" ]] || continue
    unit="$(sed -n 's/^[[:space:]]*Unit[[:space:]]*=[[:space:]]*\(.*[^[:space:]]\)[[:space:]]*$/\1/p' \
      "$path" | tail -n 1)"
    [[ -n "$unit" ]] || unit="$(basename "$path" .timer).service"
    [[ "$unit" == "$1" ]] && { basename "$path"; return 0; }
  done
  return 1
}

# archiver#345: `enable --now` only where it means something. A service a timer starts
# is the timer's to start, and --now would start it off schedule (a real Status
# check-in, for the drift check); a unit with no [Install] has nothing to enable.
note_new_unit() {
  local timer
  if [[ "$1" == *.service ]] && timer="$(timer_of "$1")"; then
    note "$1 is new here; $timer triggers it, so there is nothing to enable"
  elif grep -q '^[[:space:]]*\[Install\]' "$release/deploy/$1"; then
    note "$1 is new here and not enabled. If it should run: sudo systemctl enable --now $1"
  else
    note "$1 is new here and has no [Install], so there is nothing to enable;" \
      "it runs only when another unit starts it"
  fi
}

install_units() {
  local name unit changed=() added=() timers=()
  { mkdir -p "$backup/units" && : >"$backup/added"; } ||
    { note "cannot keep the installed units aside in $backup"; return 1; }
  while read -r name; do
    unit="$UNIT_DIR/$name"
    cmp -s "$release/deploy/$name" "$unit" && continue
    if [[ -e "$unit" ]]; then
      cp "$unit" "$backup/units/$name" ||
        { note "cannot keep $unit aside; not installing it"; return 1; }
      changed+=("$name")
    else
      echo "$name" >>"$backup/added"
      added+=("$name")
    fi
    [[ "$name" != *.timer ]] || timers+=("$name")
    sudo -n install -m 644 "$release/deploy/$name" "$unit" ||
      { note "installing $name in $UNIT_DIR failed"; return 1; }
  done < <(units_of_release)
  ((${#changed[@]} + ${#added[@]})) || return 0
  sudo -n systemctl daemon-reload || { note "systemctl daemon-reload failed"; return 1; }
  for name in "${timers[@]}"; do
    sudo -n systemctl try-restart "$name" ||
      { note "systemctl try-restart $name failed: systemctl status $name"; return 1; }
  done
  local list="${changed[*]}"
  for name in "${added[@]}"; do list+=" $name (new)"; done
  note "units installed from $build: ${list# }"
  journal "live units from $build: ${list# }"
  for name in "${added[@]}"; do note_new_unit "$name"; done
}

units_replaced() {
  compgen -G "$backup/units/*" >/dev/null || [[ -s "$backup/added" ]]
}

restore_units() {
  local path name timers=() any=0
  for path in "$backup/units"/*; do
    [[ -f "$path" ]] || continue
    name="$(basename "$path")"
    sudo -n install -m 644 "$path" "$UNIT_DIR/$name" || note "restoring $name failed: $path"
    [[ "$name" != *.timer ]] || timers+=("$name")
    any=1
  done
  if [[ -f "$backup/added" ]]; then
    while read -r name; do
      sudo -n rm -f "$UNIT_DIR/$name" || note "removing $UNIT_DIR/$name failed"
      any=1
    done <"$backup/added"
  fi
  ((any)) || return 0
  sudo -n systemctl daemon-reload || note "systemctl daemon-reload failed"
  for name in "${timers[@]}"; do
    sudo -n systemctl try-restart "$name" || note "systemctl try-restart $name failed"
  done
  journal "live units restored"
}

# A unit installed here that this release's deploy/ lacks: deploy.sh never
# removes one, so it keeps running. After a rollback past archiver#338 the
# drift timer runs a build with no src.core.drift, and co-archiver-drift goes
# missing (processor#35 CR 7). A note, never a removal: retiring a unit is the
# operator's. Only archiver's own units: the host's others are not its business.
note_units_not_in_release() {
  local path name
  for path in "$UNIT_DIR"/archiver.service "$UNIT_DIR"/archiver-*.service "$UNIT_DIR"/archiver-*.timer; do
    [[ -f "$path" ]] || continue
    name="$(basename "$path")"
    [[ -f "$release/deploy/$name" ]] && continue
    note "$name is installed but not in this release's deploy/; it keeps running." \
      "If it should not: sudo systemctl disable --now $name (docs/MONITORING.md § The drift check)"
  done
  return 0
}

compare_host_configs() {
  local entry rel dest
  for entry in "${HOST_CONFIGS[@]}"; do
    rel="${entry%%=*}" dest="$ETC/${entry#*=}"
    [[ -f "$release/deploy/$rel" ]] || continue
    if [[ ! -e "$dest" ]]; then
      note "host config deploy/$rel is not installed at $dest; install it by hand (deploy/README.md)"
    elif ! cmp -s "$release/deploy/$rel" "$dest"; then
      note "host config deploy/$rel differs from $dest; install it by hand (deploy/README.md)"
    fi
  done
  return 0
}

# --- switch and verify -----------------------------------------------------

swap() { # <target path>: rename(2) over the old link, so there is never no link
  sudo -n ln -sfn "$1" "$ROOT/live.new"
  sudo -n mv -Tf "$ROOT/live.new" "$ROOT/live"
}

# What a link's tree reports as build_id: its REVISION, else null, as
# src/core/build.py does once the units stamp nothing.
served_build() { # <link target>
  local dir rev
  dir="$(cd "$ROOT" && cd -P "$1" 2>/dev/null && pwd)" || { echo null; return 0; }
  rev="$(cat "$dir/REVISION" 2>/dev/null)" || rev=""
  [[ -n "$rev" ]] && echo "\"$rev\"" || echo null
}

verify_health() { # <want>: a JSON value, or * for any answer
  local want="$1" health="" deadline=$((SECONDS + VERIFY_SECONDS))
  while ((SECONDS < deadline)); do
    if health="$(curl -fsS --max-time 5 "$HEALTH_URL" 2>/dev/null)" &&
      [[ "$want" == "*" || "$health" == *"\"build_id\":$want"* ]]; then
      return 0
    fi
    sleep 1
  done
  note "archiver did not report build_id $want within ${VERIFY_SECONDS}s (last /health: ${health:-none})"
  return 1
}

# `systemctl start` on a oneshot mid-pass merges into that pass, which started
# on the old release. Wait it out (status CR 2).
wait_for_idle_probe() {
  local deadline=$((SECONDS + PROBE_WAIT_SECONDS))
  while [[ "$(systemctl show -p ActiveState --value "$PROBE")" == activating ]]; do
    ((SECONDS < deadline)) || { note "$PROBE has been running for ${PROBE_WAIT_SECONDS}s"; return 1; }
    sleep 1
  done
}

schema_serves() {
  local out rc=0
  out="$(against live python -m src.core.schema_state)" || rc=$?
  ((rc == 0)) || { note "live: the schema cannot serve $build: ${out:-exit $rc}"; return 1; }
}

restart_and_verify() { # <want>
  sudo -n systemctl reset-failed "$API" || true
  sudo -n systemctl restart "$API" || { note "systemctl restart $API failed"; return 1; }
  wait_for_idle_probe || return 1
  sudo -n systemctl start "$PROBE" ||
    { note "the $PROBE pass failed on $build: journalctl -u ${PROBE%.service} -n 50"; return 1; }
  verify_health "$1" && schema_serves
}

# A failed first deploy: nothing to switch back to but the units it replaced,
# which run the checkout. Put them back, drop the link nothing runs, and prove
# the API answers on them.
first_deploy_failed() {
  units_replaced || dead "live failed on $build, and there is nothing to switch back to"
  restore_units
  sudo -n rm -f "$ROOT/live" || note "removing $ROOT/live failed"
  sudo -n systemctl reset-failed "$API" || true
  sudo -n systemctl restart "$API" || true
  if verify_health "*"; then
    journal "live failed on $build; the units it replaced are back, answering"
    die "live failed on $build; the units it replaced are back, and archiver is answering on them"
  fi
  journal "live failed on $build; the units it replaced are back, NOT answering"
  dead "live failed on $build; the units it replaced are back, and archiver is NOT answering:" \
    "journalctl -u $API -n 50"
}

previous_link="$(readlink "$ROOT/live" 2>/dev/null || true)"
previous="$(release_of live)"

migrate rehearsal || die "rehearsal on archiver_dev failed; nothing switched"
grant_readers rehearsal
migrate live
grant_readers live
swap "releases/$build"
journal "live -> $build (was ${previous_link:-nothing})"
units_ok=1
install_units || units_ok=0

if ((units_ok)) && restart_and_verify "\"$build\""; then
  note "live is on $build"
else
  [[ -n "$previous" ]] || first_deploy_failed
  if [[ "$previous" == "$build" ]]; then
    units_replaced ||
      dead "live failed on $build, which it was already running; there is nothing to switch back to"
    old="\"$build\"" back="put back the units it replaced, on $build"
  else
    old="$(served_build "$previous_link")" back="switched back to $previous"
    swap "$previous_link"
  fi
  restore_units
  sudo -n systemctl reset-failed "$API" || true
  sudo -n systemctl restart "$API" || true
  if wait_for_idle_probe && sudo -n systemctl start "$PROBE" && verify_health "$old"; then
    journal "live rolled back to $previous after $build failed ($back)"
    die "live failed on $build; $back, which is answering"
  fi
  journal "live failed on $build; $back, which is NOT answering"
  dead "live failed on $build; $back, which is NOT answering: journalctl -u $API -u ${PROBE%.service} -n 50"
fi
compare_host_configs
note_units_not_in_release

# --- prune -----------------------------------------------------------------

linked=" $(release_of live) "
# shellcheck disable=SC2012 # names are 12 hex characters
ls -1t "$ROOT/releases" | tail -n +$((KEEP + 1)) | while read -r old; do
  [[ "$linked" == *" $old "* ]] && continue
  note "pruning release $old"
  { sudo -n rm -f "$ROOT/releases/$old/REVISION" && sudo -n rm -rf "${ROOT:?}/releases/$old"; } ||
    note "prune failed for $old; remove it by hand: sudo rm -rf $ROOT/releases/$old"
done
