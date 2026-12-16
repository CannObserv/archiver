#!/usr/bin/env bash
# The tested-tree rule (archiver#460): whether a push commit's code already
# passed CI on a pull request, so its push run need not run it again.
#
#   scripts/ci_tested.sh <sha>     run inside a checkout that has <sha> and its parents
#
# One rule, read twice. CI's merge-check job runs this checkout's copy to skip
# a push run's jobs; scripts/deploy.sh runs origin/main's copy to accept a push
# run whose jobs were skipped. Both read the same evidence, so a skip never lets
# an untested tree deploy.
#
# <sha> is tested when it has two parents, M^1 the base and M^2 the PR head,
# and a pull_request run of ci.yml
#   - from this repo (never a fork's), with head_sha == M^2,
#   - concluded success, every job success except merge-check (skipped, as on
#     every pull_request run), REQUIRED_JOBS among them,
#   - whose lint job states, in a step named "tested tree <sha>", a tree equal
#     to <sha>'s own.
# A pull_request run tests GitHub's synthetic merge of the head into the base
# as the base stood when the run began; its head_sha names only the head. The
# tree is what says the code was the same: a base that moved since is another
# tree, and the push run runs in full. Branch protection is not relied on.
#
# The evidence is GitHub's record of the PR run: a rollback to an old merge
# whose run GitHub no longer lists is not tested here, and deploys with
# --skip-ci, saying why.
#
# Exits 0 with the evidence, {"id","html_url","tree"}, as one JSON line; 1 when
# not tested, the reason on stderr; 2 when git or GitHub gave no usable answer.
#
# Unauthenticated unless CI_TESTED_TOKEN is set, sent from a file, never argv.
# The caller picks the token, never this script: CI's merge-check passes its
# GITHUB_TOKEN, deploy.sh its own (DEPLOY_GITHUB_TOKEN, else GH_TOKEN; #672).
# deploy.sh was anonymous until #672, budgeting 60 an hour per host; GitHub
# counts them against exe.dev's shared outbound address instead (32.185.164.108
# on 2026-12-16, spent by others when #671's deploy asked).
# Calls: one runs list, then one jobs list per candidate, at most MAX_CANDIDATES.
set -euo pipefail

REPO="CannObserv/archiver"
GITHUB_API="https://api.github.com/repos/$REPO"
# tests/deploy and tests/ci hold this to deploy.sh's CI_JOBS and to ci.yml.
REQUIRED_JOBS=(lint test)
SKIP_JOB=merge-check
TREE_STEP="tested tree"
MAX_CANDIDATES=3

say() { echo "ci_tested: $*" >&2; }
nope() {
  say "$*"
  exit 1
}
broke() {
  say "$*"
  exit 2
}

(($# == 1)) || broke "usage: scripts/ci_tested.sh <sha>"
sha="$(git rev-parse --verify --quiet "$1^{commit}")" || broke "cannot resolve $1 here"
tree="$(git rev-parse "$sha^{tree}")"
read -r -a parents <<<"$(git rev-list --parents -n 1 "$sha")"
((${#parents[@]} == 3)) ||
  nope "${sha:0:12} is not a merge (it has $((${#parents[@]} - 1)) parent(s)): a direct push runs in full"
head="${parents[2]}"

auth=""
if [[ -n "${CI_TESTED_TOKEN:-}" ]]; then
  auth="$(mktemp)"
  trap 'rm -f "$auth"' EXIT
  printf 'Authorization: Bearer %s\n' "$CI_TESTED_TOKEN" >"$auth"
fi

github() { # <path>
  local out
  local args=(-sS --fail-with-body --max-time 10 -H 'Accept: application/vnd.github+json')
  [[ -z "$auth" ]] || args+=(-H "@$auth")
  if out="$(curl "${args[@]}" "$GITHUB_API/$1")"; then
    jq -e 'type == "object"' <<<"$out" >/dev/null 2>&1 ||
      broke "GitHub's answer to $1 is not the JSON expected"
    printf '%s\n' "$out"
    return
  fi
  out="$(jq -r '.message // empty' <<<"$out" 2>/dev/null)" || out=""
  broke "GitHub did not answer $1.${out:+ GitHub says: $out}"
}

runs="$(github "actions/workflows/ci.yml/runs?head_sha=$head&event=pull_request&per_page=100")"
candidates="$(jq -c --arg head "$head" --arg repo "$REPO" --argjson max "$MAX_CANDIDATES" '
  [.workflow_runs[]
    | select(.event == "pull_request" and .head_sha == $head
        and .head_repository.full_name == $repo
        and .status == "completed" and .conclusion == "success")]
  | sort_by(.created_at) | reverse | .[:$max] | .[]' <<<"$runs")" ||
  broke "GitHub's runs for ${head:0:12} are not the JSON expected"
[[ -n "$candidates" ]] ||
  nope "no passing pull_request run of ci.yml on ${head:0:12}, the head ${sha:0:12} merged"

reasons=()
while read -r run; do
  id="$(jq -r .id <<<"$run")"
  jobs="$(github "actions/runs/$id/jobs?per_page=100")"
  verdict="$(jq -r --arg required "${REQUIRED_JOBS[*]}" --arg skip "$SKIP_JOB" \
    --arg step "$TREE_STEP" --arg tree "$tree" '
    [ (.jobs[] | select(if .name == $skip then .conclusion != "skipped" else .conclusion != "success" end)
        | "\(.name) (\(.conclusion // .status))"),
      (($required | split(" "))[] as $name | select(any(.jobs[]; .name == $name) | not)
        | "\($name) (not in the run)")
    ] as $bad
    | ([.jobs[] | select(.name == "lint") | .steps[]?.name
        | select(startswith($step + " ")) | ltrimstr($step + " ")] | first) as $tested
    | if ($bad | length) > 0 then "jobs: " + ($bad | join(", "))
      elif $tested == null then "lint states no tested tree (a run from before #460?)"
      elif $tested != $tree then "tested tree \($tested[:12]), not \($tree[:12])"
      else "ok" end' <<<"$jobs")" ||
    broke "GitHub's jobs for run $id are not the JSON expected"
  if [[ "$verdict" == ok ]]; then
    jq -c --arg tree "$tree" '{id, html_url, tree: $tree}' <<<"$run"
    exit 0
  fi
  reasons+=("run $id: $verdict")
done <<<"$candidates"

nope "no passing pull_request run tested ${sha:0:12}'s tree ${tree:0:12}: $(
  IFS=';'
  echo "${reasons[*]}"
)"
