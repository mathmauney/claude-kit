#!/usr/bin/env bash
# Block until a new PR requests your review, so a background run's exit is the notification.
#
# Usage: bash watch-review-queue.sh [interval-seconds] [--include-drafts] [--tz ZONE] [--hours H1-H2] [--days D1-D2]
#
# Polls `gh search prs --review-requested=@me` every interval (default 900s), but only on
# days D1-D2 (ISO weekday numbers, default 1-5 = Mon-Fri) from hour H1 up to but not including
# H2 (default 8-18), in time zone ZONE (default: the machine's local zone).
# State lives in $REVIEW_KIT_STATE (default ~/.claude/state/review-queue). The last-seen queue
# is seen.txt there (one PR URL per line, sorted); /review-queue seeds
# it from its own queue before starting this, and a missing file is seeded on the first poll.
# Exits 0 and prints one line per PR that was not in the last-seen queue:
#   NEW <pr-url>\t<title> -> notify the user, restart this watcher (see /review-queue Step 6)
# A PR that leaves the queue and is re-requested later counts as new again, unless its URL
# is in dispatched.txt (a review session was already started
# for it; that session's own PR watch covers new pushes). Those never wake anyone.
# The NEW lines are also appended to pending.txt before printing,
# because a background task's stdout can be lost across an app restart or sleep; the wake turn
# reads and clears that file.
# Only one watcher runs at a time; a second one prints ALREADY_RUNNING <pid> and exits 0.
# A failed gh call (VPN drop, rate limit) is retried, never treated as a change.
set -u

usage() {
  echo "usage: $0 [interval-seconds] [--include-drafts] [--tz ZONE] [--hours H1-H2] [--days D1-D2]" >&2
  exit 2
}

interval=900
include_drafts=no
tz=
hours=8-18
days=1-5
while [ $# -gt 0 ]; do
  case $1 in
    --include-drafts) include_drafts=yes ;;
    --tz) [ $# -ge 2 ] || usage; tz=$2; shift ;;
    --hours) [ $# -ge 2 ] || usage; hours=$2; shift ;;
    --days) [ $# -ge 2 ] || usage; days=$2; shift ;;
    *[!0-9]*|'') usage ;;
    *) interval=$1 ;;
  esac
  shift
done
case $hours in [0-9]*-[0-9]*) ;; *) usage ;; esac
case $days in [1-7]-[1-7]) ;; *) usage ;; esac
hour_from=$((10#${hours%-*})); hour_to=$((10#${hours#*-}))
day_from=${days%-*}; day_to=${days#*-}

state_dir=${REVIEW_KIT_STATE:-$HOME/.claude/state/review-queue}
seen=$state_dir/seen.txt
dispatched=$state_dir/dispatched.txt
pidfile=$state_dir/watcher.pid
pending=$state_dir/pending.txt
mkdir -p "$state_dir"

if [ -f "$pidfile" ]; then
  other=$(cat "$pidfile")
  if [ -n "$other" ] && [ "$other" != "$$" ] && kill -0 "$other" 2>/dev/null; then
    echo "ALREADY_RUNNING $other"
    exit 0
  fi
fi
echo $$ > "$pidfile"
trap 'rm -f "$pidfile"' EXIT

if [ "$include_drafts" = yes ]; then
  filter='.[] | "\(.url)\t\(.title)"'
else
  filter='.[] | select(.isDraft | not) | "\(.url)\t\(.title)"'
fi

now() {
  if [ -n "$tz" ]; then TZ=$tz date "$@"; else date "$@"; fi
}

in_working_hours() {
  local dow hour
  dow=$(now +%u)
  hour=$((10#$(now +%H)))
  [ "$dow" -ge "$day_from" ] && [ "$dow" -le "$day_to" ] && [ "$hour" -ge "$hour_from" ] && [ "$hour" -lt "$hour_to" ]
}

while :; do
  if in_working_hours; then
    if current=$(gh search prs --review-requested=@me --state=open --limit 100 \
        --json url,isDraft,title --jq "$filter" 2>/dev/null); then
      current=$(printf '%s\n' "$current" | sed '/^$/d' | sort -u)
      urls=$(printf '%s\n' "$current" | cut -f1 | sed '/^$/d' | sort -u)
      if [ -f "$seen" ]; then
        new_urls=$(comm -13 "$seen" <(printf '%s\n' "$urls"))
        if [ -n "$new_urls" ] && [ -s "$dispatched" ]; then
          new_urls=$(comm -23 <(printf '%s\n' "$new_urls") <(sort -u "$dispatched"))
        fi
      else
        new_urls=
      fi
      printf '%s\n' "$urls" | sed '/^$/d' > "$seen"
      if [ -n "$new_urls" ]; then
        lines=$(printf '%s\n' "$current" | awk -F'\t' 'NR==FNR { want[$0]=1; next } ($1 in want) { print "NEW " $0 }' \
          <(printf '%s\n' "$new_urls") -)
        printf '%s\n' "$lines" >> "$pending"
        printf '%s\n' "$lines"
        exit 0
      fi
    fi
  fi
  sleep "$interval"
done
