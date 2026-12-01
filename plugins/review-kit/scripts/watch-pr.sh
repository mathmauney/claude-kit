#!/usr/bin/env bash
# Block until a PR changes, so a background run's exit is the notification.
#
# Usage: bash watch-pr.sh <owner/repo> <pr-number> <last-reviewed-sha> [interval-seconds]
#
# Exits 0 and prints one line when the PR is no longer OPEN or its head SHA
# differs from <last-reviewed-sha>:
#   CLOSED <sha> / MERGED <sha>   -> stop watching
#   PUSHED <new-sha>              -> re-review, then restart with the new SHA
# A failed or empty gh call (VPN drop, rate limit) is retried, never treated as a change.
set -u

if [ $# -lt 3 ]; then
  echo "usage: $0 <owner/repo> <pr-number> <last-reviewed-sha> [interval-seconds]" >&2
  exit 2
fi

repo=$1
pr=$2
last_sha=$3
interval=${4:-900}

while :; do
  # One field per line, so no word splitting is involved in parsing.
  if out=$(gh pr view "$pr" --repo "$repo" --json state,headRefOid --jq '.state, .headRefOid' 2>/dev/null); then
    state=$(printf '%s\n' "$out" | sed -n 1p)
    head=$(printf '%s\n' "$out" | sed -n 2p)
    if [ -n "$state" ] && [ -n "$head" ]; then
      if [ "$state" != "OPEN" ]; then
        echo "$state $head"
        exit 0
      fi
      if [ "$head" != "$last_sha" ]; then
        echo "PUSHED $head"
        exit 0
      fi
    fi
  fi
  sleep "$interval"
done
