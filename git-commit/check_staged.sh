#!/usr/bin/env bash
# Pre-commit guard: fail loudly when the staged set looks like data, weights or build junk.
#
# Usage (run from the repo root; replace <skills> with where this collection lives):
#   bash <skills>/git-commit/check_staged.sh             # check the index, exit 1 on problems
#   SKILL_COMMIT_MAX_MB=2 bash <skills>/git-commit/check_staged.sh   # lower the per-file size budget
#   bash <skills>/git-commit/check_staged.sh --warn-only  # report but never fail (dry runs)
#
# Checks
#   1. per-file staged size (default 5 MB)
#   2. extension blocklist: datasets, checkpoints, videos, archives
#   3. paths a .gitignore rule already excludes (i.e. force-added by accident)
#   4. secrets / local state (.env, keys)
#
# Exit codes: 0 clean, 1 problems found.
set -uo pipefail

MAX_MB="${SKILL_COMMIT_MAX_MB:-5}"
WARN_ONLY=0
[ "${1:-}" = "--warn-only" ] && WARN_ONLY=1

git rev-parse --git-dir > /dev/null 2>&1 || { echo "[check] not a git repository"; exit 1; }
cd "$(git rev-parse --show-toplevel)" || exit 1

mapfile -t staged < <(git diff --cached --name-only --diff-filter=ACMR)
if [ "${#staged[@]}" -eq 0 ]; then
  echo "[check] nothing staged"
  exit 0
fi

problems=0
note() { printf '%s\n' "$*"; }
fail() { printf '  ✗ %s\n' "$*"; problems=$((problems + 1)); }

note "== staging: ${#staged[@]} file(s)"

# ---------------------------------------------------------------- 2. extensions
BLOCK_RE='\.(npz|npy|h5|hdf5|parquet|feather|pkl|pickle|pt|pth|onnx|ckpt|safetensors|bin|mp4|mov|avi|mkv|webm|zip|tar|tgz|7z)$'
hits=()
for f in "${staged[@]}"; do
  [[ "$f" =~ $BLOCK_RE ]] && hits+=("$f")
done
if [ "${#hits[@]}" -gt 0 ]; then
  note "== blocked extensions"
  for f in "${hits[@]}"; do fail "$f  (data/weight/binary — add a .gitignore rule instead)"; done
fi

# ---------------------------------------------------------------- 3. ignored paths
force_added=()
for f in "${staged[@]}"; do
  git check-ignore -q --no-index "$f" 2>/dev/null && force_added+=("$f")
done
if [ "${#force_added[@]}" -gt 0 ]; then
  note "== staged but matched by .gitignore"
  for f in "${force_added[@]}"; do fail "$f  (a .gitignore rule already excludes this path)"; done
fi

# ---------------------------------------------------------------- 4. secrets
SECRET_RE='(^|/)(\.env(\..*)?|id_rsa|id_ed25519|\.netrc|\.pypirc|credentials|secrets?\.(json|ya?ml))$'
hits=()
for f in "${staged[@]}"; do
  [[ "$f" =~ $SECRET_RE ]] && hits+=("$f")
done
if [ "${#hits[@]}" -gt 0 ]; then
  note "== possible secrets / local state"
  for f in "${hits[@]}"; do fail "$f  (credentials must never be committed)"; done
fi

# ---------------------------------------------------------------- 1/5. sizes
# blob sizes of the staged entries, NUL-safe so paths with spaces survive
sizes=()
while IFS=$'\t' read -r size path; do
  [ -n "${size:-}" ] && sizes+=("$size|$path")
done < <(
  git ls-files -s -z -- "${staged[@]}" |
    while IFS= read -r -d '' entry; do
      meta="${entry%%$'\t'*}"; path="${entry#*$'\t'}"
      sha=$(printf '%s' "$meta" | awk '{print $2}')
      size=$(git cat-file -s "$sha" 2>/dev/null || echo 0)
      printf '%s\t%s\n' "$size" "$path"
    done
)

limit=$(( MAX_MB * 1024 * 1024 ))
total=0
big=()
note "== per-file budget: ${MAX_MB} MB"
for item in "${sizes[@]}"; do
  size=${item%%|*}; path=${item#*|}
  total=$(( total + size ))
  if [ "$size" -ge "$limit" ]; then
    big+=("$path  ($(( size / 1024 / 1024 )) MB)")
  fi
done
if [ "${#big[@]}" -gt 0 ]; then
  note "== over budget"
  for b in "${big[@]}"; do fail "$b"; done
fi

note "== total staged: $(( total / 1024 )) KB"
ext_summary=$(git diff --cached --name-only | sed -n 's/.*\(\.[A-Za-z0-9]\{1,6\}\)$/\1/p' | sort | uniq -c | sort -rn | head -8)
if [ -n "$ext_summary" ]; then
  note "== by extension"
  printf '%s\n' "$ext_summary" | sed 's/^/  /'
fi

if [ "$problems" -gt 0 ]; then
  note ""
  note "[check] FAILED: $problems problem(s). Unstage with:  git restore --staged <path>"
  if [ "$WARN_ONLY" -eq 1 ]; then
    note "[check] --warn-only: not failing"
    exit 0
  fi
  exit 1
fi
note "[check] OK"
