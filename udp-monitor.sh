#!/usr/bin/env bash
set -eu
first=${1:-28540}
last=${2:-28545}
printf 'unix\tport\tdrops\tqueued_bytes\tsockets\n'
while :; do
  ts=$(date +%s.%N)
  awk -v t="$ts" -v first="$first" -v last="$last" '
    $1 ~ /:$/ {
      split($2, addr, ":"); port = strtonum("0x" addr[2])
      if (port < first || port > last) next
      split($5, q, ":")
      drops[port] += $NF
      queued[port] += strtonum("0x" q[2])
      sockets[port]++
    }
    END {
      for (p in sockets) printf "%s\t%d\t%d\t%d\t%d\n", t, p, drops[p], queued[p], sockets[p]
    }' /proc/net/udp /proc/net/udp6
  sleep 0.2
done
