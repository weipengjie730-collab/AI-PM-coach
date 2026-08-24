#!/bin/zsh
cd "$(dirname "$0")"

if curl -s http://127.0.0.1:8787/api/bootstrap >/dev/null 2>&1; then
  open http://127.0.0.1:8787
  exit 0
fi

python3 server.py &
server_pid=$!
sleep 1
open http://127.0.0.1:8787
wait $server_pid
