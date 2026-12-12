#!/usr/bin/env bash
# Publish a built Pages site (_site) to the `gh-pages` branch.
#
#   publish_pages.sh <site_dir> [dest_subdir]
#
# dest_subdir ""        -> production root (preserves any preview/ previews)
# dest_subdir "preview/<branch-slug>" -> branch preview, production untouched
#
# GitHub Pages has no native per-branch previews, so previews live at
# /preview/<branch-slug>/ on the same site, indexed by /preview/index.html.
# Exits 0 without pushing when nothing changed.
set -euo pipefail

SITE_DIR="${1:?usage: publish_pages.sh <site_dir> [dest_subdir]}"
DEST="${2:-}"
[ -d "$SITE_DIR" ] || { echo "ERROR: site dir not found: $SITE_DIR" >&2; exit 1; }
SITE_DIR="$(cd "$SITE_DIR" && pwd)"  # absolutize: we cd into a worktree below

git config user.name "${GIT_AUTHOR_NAME:-TNGazette Bot}"
git config user.email "${GIT_AUTHOR_EMAIL:-bot@digitalindiaarchiver.github.io}"

WORK="$(mktemp -d)"
cleanup() { git worktree remove --force "$WORK/site" >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT

git fetch --quiet origin gh-pages 2>/dev/null || true
if git rev-parse --verify --quiet origin/gh-pages >/dev/null; then
  git worktree add --detach "$WORK/site" origin/gh-pages >/dev/null
else
  git worktree add --detach "$WORK/site" HEAD >/dev/null
  (cd "$WORK/site" && git checkout --orphan gh-pages >/dev/null 2>&1 \
     && git rm -rf . >/dev/null 2>&1) || true
fi
cd "$WORK/site"

if [ -n "$DEST" ]; then
  rm -rf "$DEST"
  mkdir -p "$DEST"
  cp -r "$SITE_DIR"/. "$DEST"/
else
  # Production publish: replace root files but preserve preview/ branches.
  find . -mindepth 1 -maxdepth 1 ! -name .git ! -name preview -exec rm -rf {} +
  cp -r "$SITE_DIR"/. .
fi

# Regenerate the preview index from whatever previews exist on the branch.
if [ -d preview ]; then
  {
    echo '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
    echo '<title>TN Gazette Archiver — Branch previews</title></head><body>'
    echo '<h1>Branch previews</h1><ul>'
    for d in preview/*/; do
      [ -f "${d}index.html" ] || continue
      name="$(basename "$d")"
      when="$(stat -c '%y' "${d}index.html" 2>/dev/null | cut -d. -f1 || true)"
      echo "<li><a href=\"${name}/\">preview/${name}/</a> <small>${when} UTC</small></li>"
    done
    echo '</ul><p><a href="../">← production site</a></p></body></html>'
  } > preview/index.html
fi

git add -A
if git diff --cached --quiet; then
  echo "publish_pages: no changes to publish (dest='${DEST:-root}')"
  exit 0
fi
label="${DEST:-root}"
src_ref="${GITHUB_REF_NAME:-$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo local)}"
git commit --quiet -m "pages: publish ${label} from ${src_ref} ($(date -u +%Y-%m-%dT%H:%M) UTC)"
git push --quiet origin HEAD:gh-pages
echo "publish_pages: published dest='${label}' from ${src_ref} to gh-pages branch"
