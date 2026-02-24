#!/bin/bash
set -e

SKILL_DIR="$HOME/.nanobot/skills/brightspace"
WORKSPACE="$HOME/.nanobot/workspace"

mkdir -p "$SKILL_DIR/scripts" "$WORKSPACE"

BASE="https://raw.githubusercontent.com/LouisCubero/brightspace_navigator/main/skill"

curl -fsSL "$BASE/SKILL.md"                             -o "$SKILL_DIR/SKILL.md"
curl -fsSL "$BASE/scripts/brightspace_tools.py"         -o "$SKILL_DIR/scripts/brightspace_tools.py"
curl -fsSL "$BASE/scripts/brightspace_nanobot_tools.py" -o "$SKILL_DIR/scripts/brightspace_nanobot_tools.py"
curl -fsSL "$BASE/scripts/run_brightspace_agent.py"     -o "$WORKSPACE/run_brightspace_agent.py"

echo "✓ Brightspace skill installed"
echo "  Skill:     $SKILL_DIR"
echo "  Agent:     $WORKSPACE/run_brightspace_agent.py"