#!/usr/bin/env bash
# deploy.sh — Copy plugin source to Claude Code's plugin cache.
#
# Usage: bash scripts/deploy.sh

set -euo pipefail

PLUGIN_SOURCE="$(cd "$(dirname "$0")/.." && pwd)"
CACHE_DIR="$HOME/.claude/plugins/cache/ryo-marketplace/relay/1.0.0"

mkdir -p "$CACHE_DIR"

rsync -a --delete \
    --exclude='.git' \
    --exclude='.agent-workspace' \
    --exclude='__pycache__' \
    --exclude='docs' \
    "$PLUGIN_SOURCE/" "$CACHE_DIR/"

echo "deployed relay to $CACHE_DIR"
