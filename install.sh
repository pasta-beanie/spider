#!/bin/bash
# Link `spider` into ~/.local/bin. Safe to run again.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/bin"
chmod +x "$HERE/spider.py"
ln -sfn "$HERE/spider.py" "$HOME/.local/bin/spider"
echo "linked spider -> $HERE/spider.py"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "add ~/.local/bin to your PATH";; esac
