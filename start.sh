#!/usr/bin/env bash
cd "$(dirname "$0")"
if [ ! -f config.json ]; then
  cp config.example.json config.json
  echo "Created config.json - fill in your Telegram bot token, then run ./start.sh again."
  exit 0
fi
exec python3 -X utf8 bridge.py
