#!/bin/zsh
set -eu
cd "$(dirname "$0")"
umask 077
if [[ ! -x .venv/bin/python ]]; then python3 -m venv .venv; fi
if ! .venv/bin/python -c 'import requests, PIL, flask, waitress' >/dev/null 2>&1; then
  .venv/bin/python -m pip install -r requirements.txt
fi
if curl -fsS --max-time 2 http://127.0.0.1:17865/ | grep -q 'Argus Panoptes'; then
  open http://127.0.0.1:17865/
else
  exec .venv/bin/python -m argus --open
fi
