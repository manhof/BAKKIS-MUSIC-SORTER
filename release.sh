#!/usr/bin/env bash
# One-command local release script for Music Sorter.
# Runs tests -> Developer ID sign -> Apple notarize & staple (.app, .zip, .dmg)
# -> Gatekeeper verification -> git tag & GitHub Release.
#
# Zero secrets or personal identifiers are stored in this script; signing identity
# and notarytool credentials are read dynamically from your local macOS Keychain.
#
# Usage:
#   ./release.sh              Build, sign, notarize, tag, and publish GitHub Release
#   ./release.sh --draft      Same, but publish GitHub Release as a draft
#   ./release.sh --dry-run    Build, sign, notarize, and verify Gatekeeper only (no tag/upload)
#   ./release.sh --skip-tests Skip pytest preflight

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")" && pwd -P)"
cd "$REPO_ROOT"

DRY_RUN=0
DRAFT_FLAG=()
SKIP_TESTS=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --draft) DRAFT_FLAG=(--draft) ;;
    --skip-tests) SKIP_TESTS=1 ;;
    -h|--help)
      sed -n '2,13p' "$0"
      exit 0
      ;;
    *)
      echo "[release] Unknown option: $arg" >&2
      exit 2
      ;;
  esac
done

VENV_PY="$REPO_ROOT/.venv/bin/python"
[[ -x "$VENV_PY" ]] || { echo "[release] ERROR: .venv missing. Run ./build_mac_app.sh first." >&2; exit 1; }

if (( DRY_RUN == 0 )); then
  if [[ -n "$(git status --porcelain)" ]]; then
    echo "[release] ERROR: Working tree has uncommitted changes. Commit or stash before releasing." >&2
    exit 1
  fi
  command -v gh >/dev/null 2>&1 || { echo "[release] ERROR: GitHub CLI (gh) not found." >&2; exit 1; }
  gh auth status >/dev/null 2>&1 || { echo "[release] ERROR: Not authenticated with gh. Run 'gh auth login'." >&2; exit 1; }
fi

if (( SKIP_TESTS == 0 )); then
  echo "[release] Running pytest..."
  "$REPO_ROOT/.venv/bin/pytest" -q
fi

if [[ -z "${CODESIGN_IDENTITY:-}" ]]; then
  CODESIGN_IDENTITY="$(security find-identity -v -p codesigning | sed -n 's/.*"\(Developer ID Application: [^"]*\)".*/\1/p' | head -n 1)"
fi
if [[ -z "${CODESIGN_IDENTITY:-}" ]]; then
  echo "[release] ERROR: No valid 'Developer ID Application' certificate found in Keychain." >&2
  exit 1
fi
export CODESIGN_IDENTITY
export NOTARY_PROFILE="${NOTARY_PROFILE:-apple-notary}"

VERSION="$("$VENV_PY" -c 'import bakkis_sorter; print(bakkis_sorter.__version__)')"
TAG="v${VERSION}"
APP_BUNDLE="$REPO_ROOT/dist/Music Sorter.app"
ZIP_OUT="$REPO_ROOT/dist/Music-Sorter-${VERSION}.zip"
DMG_OUT="$REPO_ROOT/dist/Music-Sorter-${VERSION}.dmg"

echo "[release] Building, signing, and notarizing Music Sorter ${TAG}..."
./build_mac_app.sh

echo "[release] Verifying Gatekeeper acceptance & stapled tickets..."
spctl --assess --type execute --verbose=4 "$APP_BUNDLE"
xcrun stapler validate "$APP_BUNDLE"
xcrun stapler validate "$DMG_OUT"

if (( DRY_RUN == 1 )); then
  echo "[release] Dry run complete! Verified artifacts:"
  echo "  $APP_BUNDLE"
  echo "  $ZIP_OUT"
  echo "  $DMG_OUT"
  exit 0
fi

if ! git rev-parse "$TAG" >/dev/null 2>&1; then
  git tag -a "$TAG" -m "Music Sorter ${TAG}"
fi
git push origin HEAD
git push origin "$TAG"

if gh release view "$TAG" >/dev/null 2>&1; then
  echo "[release] Updating existing GitHub Release ${TAG} assets..."
  gh release upload "$TAG" "$ZIP_OUT" "$DMG_OUT" --clobber
else
  echo "[release] Creating GitHub Release ${TAG}..."
  gh release create "$TAG" "$ZIP_OUT" "$DMG_OUT" \
    --title "Music Sorter ${TAG}" \
    --generate-notes \
    "${DRAFT_FLAG[@]}"
fi

echo "[release] Done -> Music Sorter ${TAG} released!"
