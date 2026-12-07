#!/usr/bin/env bash
# Build the EECS 452 submission zip (20YY-Team-#-report.zip) from the committed files only,
# so no junk (.log, __pycache__, .DS_Store, models, build output) ends up in it.
# Put the report and poster PDFs at the repo root (and any videos in videos/) and commit them first.
#   usage: bash src/hardware/scripts/make_submission_zip.sh 3   (team number, optional year)
set -euo pipefail
TEAM=${1:?team number}; YEAR=${2:-2026}
cd "$(git rev-parse --show-toplevel)"
NAME="$YEAR-Team-$TEAM-report"
git archive --format=zip --prefix="$NAME/" -o "$NAME.zip" HEAD
for f in "$YEAR-Team-$TEAM-final.pdf" "$YEAR-Team-$TEAM-poster.pdf"; do
  git cat-file -e "HEAD:$f" 2>/dev/null || echo "warning: $f is not committed yet"
done
if git ls-tree -r --name-only HEAD | grep -q ' '; then echo "warning: some paths contain spaces"; fi
ls -lh "$NAME.zip"
