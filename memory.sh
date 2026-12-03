#!/usr/bin/env bash
set -eu

declare -a status_files=()
declare -A ports=()
while read -r pid port; do
  file="/proc/$pid/status"
  status_files+=("$file")
  ports[$file]=$port
done < "$1"

printf 'unix\tport\trss_kib\n'
while :; do
  ts=$(date +%s.%N)
  while read -r file rss; do
    printf '%s\t%s\t%s\n' "$ts" "${ports[$file]}" "$rss"
  done < <(awk '/^VmRSS:/ { print FILENAME, $2 }' "${status_files[@]}" 2>/dev/null)
  sleep 0.5
done
