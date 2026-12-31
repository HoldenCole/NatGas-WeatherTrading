#!/bin/sh
# Runs the paper trader on this computer until Ctrl+C. Paper money only: it reads public prices and cannot place orders.
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:$PATH"
mkdir -p data/live
pid=data/live/pid
if [ -f "$pid" ] && kill -0 "$(cat "$pid")" 2>/dev/null; then echo "It is already running."; exit 1; fi

if ! command -v uv >/dev/null; then
  echo "Installing uv, which provides Python..."
  curl -LsSf https://astral.sh/uv/install.sh | sh || exit 1
fi
[ -n "$(git config user.email)" ] || { git config user.name "Paper trader"; git config user.email "paper-trader@localhost"; }
git pull -q --rebase --autostash || { echo "Could not get the latest version from GitHub."; exit 1; }
if ! git push -q --dry-run origin HEAD; then
  echo "This computer cannot push to GitHub yet. Install the GitHub CLI (https://cli.github.com), run"
  echo "    gh auth login"
  echo "and choose HTTPS, then start this script again."
  exit 1
fi
echo "Setting up..."
uv sync -q || exit 1

host() { cat data/paper/host.txt; }
say() { echo "$1" > data/paper/host.txt; git commit -qm "Paper trader: $1" -- data/paper/host.txt; git pull -q --rebase --autostash; git push -q origin HEAD; }
if [ "$(host)" != "own computer" ]; then
  [ "$(host)" = moving ] || say moving || exit 1
  printf "Taking over from the cloud copy (up to 5 minutes)"
  n=0
  while [ "$(host)" = moving ] && [ $n -lt 30 ]; do printf .; sleep 10; n=$((n + 1)); git pull -q --rebase --autostash; done
  echo
  [ "$(host)" = "own computer" ] || say "own computer" || exit 1
fi

echo $$ > "$pid"
trap 'rm -f "$pid"; echo; echo "Stopped."; exit 0' INT TERM
awake=""; command -v caffeinate >/dev/null && awake="caffeinate -i"
echo "Running. Leave this window open; Ctrl+C stops it. The page updates every 15 minutes."
while :; do
  $awake uv run -q python -m ngwx.quarter_live run 0
  echo "It stopped; starting again in 30 seconds."; sleep 30
done
