#!/usr/bin/env bash
# SessionStart: export GH_TOKEN from .env to the session's Bash calls (#466).
#
# The same hook as CannObserv/processor's (processor#115): a local replica of
# gregoryfoster/skills#334's using-github-cli hook, until it ships; then this file
# becomes the vendored symlink. It:
#   - writes one line to $CLAUDE_ENV_FILE that reads the token on each Bash call,
#     `export GH_TOKEN="$(bash <primary>/scripts/env-value.sh GH_TOKEN)"`, as data
#     from the primary checkout's .env (never executed). Never the value (#620):
#     the harness inlines that file into each call's `bash -c` argv, which any
#     local user (the archiver service user too) reads from /proc; the value
#     reaches only the call's environment, which is private to exedev. A read
#     that fails leaves GH_TOKEN unset and the call running;
#   - drops every `export GH_TOKEN=` line already there but its own: the file
#     outlives resume and compaction, so a pre-#620 session holds value lines,
#     and appending on each SessionStart piled up 19 copies;
#   - leaves a GH_TOKEN that is already set alone;
#   - says so when .env has no GH_TOKEN, when it cannot be read (no parser: the
#     submodules are not checked out), or when CLAUDE_ENV_FILE is unset
#     (anthropics/claude-code#15840), with the manual export;
#   - warns when gh is missing or older than 2.78.0 (cli/cli#11514).
#     GH_ENV_GH names the gh it checks (default gh; tests/scripts/test_gh_env.py).
# Only GH_TOKEN: cross-repo GH_TOKEN_<REPO> and every other .env name stay per
# call (#452). It never prints the token and always exits 0. Other SessionStart
# hooks run in parallel and never see this export: the refresh hook reads the
# token in its own registration.
set -uo pipefail
trap 'exit 0' EXIT

root=${CLAUDE_PROJECT_DIR:-$(git rev-parse --show-toplevel 2>/dev/null || pwd)}
# The line names the primary checkout's reader: a worktree the session started in
# can be removed while the session runs.
reader=$root/scripts/env-value.sh
if common=$(git -C "$root" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) &&
  [ -f "$(dirname "$common")/scripts/env-value.sh" ]; then
  reader=$(dirname "$common")/scripts/env-value.sh
fi
# shellcheck disable=SC2016 # literal on purpose: expanded by each Bash call, not here
line=$(printf 'export GH_TOKEN="$(bash %q GH_TOKEN 2>/dev/null)"; [ -n "$GH_TOKEN" ] || unset GH_TOKEN' "$reader")
# shellcheck disable=SC2016 # literal on purpose: the command to type, not its value
manual='export GH_TOKEN="$(bash scripts/env-value.sh GH_TOKEN)"'
FLOOR=2.78.0

gh_bin=${GH_ENV_GH:-gh}
if ! command -v -- "$gh_bin" >/dev/null 2>&1; then
  echo "gh-env: gh not found on PATH; install gh >= $FLOOR from GitHub's apt repository"
else
  have=$("$gh_bin" --version 2>/dev/null | sed -n '1s/^gh version \([0-9][0-9.]*\).*/\1/p')
  if [ -n "$have" ] && [ "$(printf '%s\n%s\n' "$have" "$FLOOR" | sort -V | head -n1)" != "$FLOOR" ]; then
    echo "gh-env: gh $have is older than $FLOOR (cli/cli#11514): gh issue/pr view can fail; use gh api"
  fi
fi

# Before anything else may exit: a value line goes even when no line is written.
# In place (same inode, the others' order kept); no other hook writes this file.
if [ -n "${CLAUDE_ENV_FILE:-}" ] && [ -f "$CLAUDE_ENV_FILE" ] &&
  grep '^export GH_TOKEN=' -- "$CLAUDE_ENV_FILE" | grep -qvxF -e "$line"; then
  kept=$(ours=$line awk '$0 == ENVIRON["ours"] || !/^export GH_TOKEN=/' "$CLAUDE_ENV_FILE") &&
    if [ -n "$kept" ]; then printf '%s\n' "$kept"; fi >"$CLAUDE_ENV_FILE"
fi

if [ -n "${GH_TOKEN:-}" ]; then
  exit 0
fi
# Read here only to check it is there: the token itself is never written.
bash "$reader" GH_TOKEN >/dev/null 2>&1
rc=$?
if [ "$rc" -eq 1 ]; then
  echo "gh-env: no GH_TOKEN in the primary checkout's .env; gh calls will be unauthenticated"
  exit 0
elif [ "$rc" -ne 0 ]; then
  echo "gh-env: could not read GH_TOKEN (scripts/env-value.sh exited $rc; git submodule update --init?); gh calls will be unauthenticated"
  exit 0
fi
if [ -z "${CLAUDE_ENV_FILE:-}" ]; then
  echo "gh-env: CLAUDE_ENV_FILE is unset, so GH_TOKEN is not exported; per call: $manual"
  exit 0
fi
if [ -f "$CLAUDE_ENV_FILE" ] && grep -qxF -e "$line" -- "$CLAUDE_ENV_FILE"; then
  exit 0
fi
printf '%s\n' "$line" >>"$CLAUDE_ENV_FILE" ||
  echo "gh-env: could not write CLAUDE_ENV_FILE; per call: $manual"
