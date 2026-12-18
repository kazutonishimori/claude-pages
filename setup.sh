#!/usr/bin/env bash
# One-time setup for the claude-pages publishing repo. Safe to run again.
#  - initialises the git repo on branch main and sets the remote
#  - creates the GitHub repo and turns on Pages (if the gh CLI is installed and signed in)
#  - makes the first commit and push
#  - installs the /publish shortcut for Claude Code (~/.claude/skills/publish)
set -euo pipefail

cd "$(dirname "$0")"
ROOT="$(pwd)"
CFG="$ROOT/claude-pages.config.json"
val() { python3 -c "import json,sys;print(json.load(open('$CFG'))['$1'])"; }
USER_="$(val github_user)"; REPO="$(val repo)"; BRANCH="$(val branch)"
REMOTE="$(val git_remote)"; BASE="$(val base_url)"

echo "==> git repo"
if [ ! -d .git ]; then
  git init -q -b "$BRANCH" 2>/dev/null || { git init -q && git checkout -q -b "$BRANCH"; }
fi
if git remote get-url origin >/dev/null 2>&1; then
  git remote set-url origin "$REMOTE"
else
  git remote add origin "$REMOTE"
fi
chmod +x bin/publish.py

if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  echo "==> GitHub repo $USER_/$REPO"
  gh repo view "$USER_/$REPO" >/dev/null 2>&1 || \
    gh repo create "$USER_/$REPO" --public --description "Pages published from Claude"
else
  echo "    (gh CLI not available: assuming github.com/$USER_/$REPO already exists)"
fi

echo "==> first commit and push"
git add -A
git diff --cached --quiet || git commit -q -m "Set up claude-pages"
git push -u origin "$BRANCH"

if command -v gh >/dev/null 2>&1 && gh auth status >/dev/null 2>&1; then
  echo "==> enabling GitHub Pages ($BRANCH, /)"
  gh api "repos/$USER_/$REPO/pages" >/dev/null 2>&1 || \
    gh api -X POST "repos/$USER_/$REPO/pages" \
      -f "source[branch]=$BRANCH" -f "source[path]=/" >/dev/null && echo "    enabled"
else
  echo "    Turn on Pages at https://github.com/$USER_/$REPO/settings/pages"
  echo "    (Source: Deploy from a branch -> $BRANCH / root)"
fi

echo "==> installing /publish shortcut for Claude Code"
mkdir -p "$HOME/.claude/skills"
if [ -e "$HOME/.claude/skills/publish" ] && [ ! -L "$HOME/.claude/skills/publish" ]; then
  echo "    ~/.claude/skills/publish exists and is not a link; left it alone"
else
  ln -sfn "$ROOT/skills/publish" "$HOME/.claude/skills/publish"
  echo "    linked ~/.claude/skills/publish -> $ROOT/skills/publish"
fi

echo
echo "Done. Site index: $BASE/"
