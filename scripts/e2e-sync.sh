#!/usr/bin/env bash
# =============================================================================
# Refresh (or check) the vendored copy of the monolith's ACL client and interop suite
# =============================================================================
# This repository is isolated in CI: its pipeline cannot clone capstone-paperless-ngx. So the
# end-to-end tests use a pinned SNAPSHOT of what they need from it, in e2e/vendor/:
#
#   paperless_ocr_acl/                         the ACL client (poc/acl/src/paperless_ocr_acl)
#   test_acl_ocr_service_interop.py            the monolith's interop suite (poc/tests)
#   SOURCE.md, SOURCE.sha256                   where it came from, and a hash of each file
#
# Nothing in e2e/vendor is edited by hand. When the monolith changes, refresh the copy from a
# sibling checkout and commit the result:
#
#   scripts/e2e-sync.sh            copy from CAPSTONE_DIR (default ../capstone-paperless-ngx)
#   scripts/e2e-sync.sh --check    only compare; exit 1 if the monolith has moved on
# =============================================================================

set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CAPSTONE_DIR="${CAPSTONE_DIR:-$ROOT/../capstone-paperless-ngx}"
VENDOR="$ROOT/e2e/vendor"
PACKAGE_SRC="$CAPSTONE_DIR/poc/acl/src/paperless_ocr_acl"
TEST_SRC="$CAPSTONE_DIR/poc/tests/test_acl_ocr_service_interop.py"

[[ -d "$PACKAGE_SRC" && -f "$TEST_SRC" ]] || {
  echo "capstone-paperless-ngx not found at $CAPSTONE_DIR (set CAPSTONE_DIR)" >&2
  exit 1
}

if [[ "${1:-}" == "--check" ]]; then
  status=0
  diff -ru --exclude=__pycache__ "$VENDOR/paperless_ocr_acl" "$PACKAGE_SRC" || status=1
  diff -u "$VENDOR/test_acl_ocr_service_interop.py" "$TEST_SRC" || status=1
  if [[ $status -eq 0 ]]; then
    echo "e2e/vendor matches $CAPSTONE_DIR"
  else
    echo "e2e/vendor is behind the monolith: run scripts/e2e-sync.sh and commit the result" >&2
  fi
  exit "$status"
fi

rm -rf "$VENDOR/paperless_ocr_acl" "$VENDOR/test_acl_ocr_service_interop.py"
mkdir -p "$VENDOR"
cp -r "$PACKAGE_SRC" "$VENDOR/paperless_ocr_acl"
find "$VENDOR/paperless_ocr_acl" -name __pycache__ -type d -prune -exec rm -rf {} +
cp "$TEST_SRC" "$VENDOR/test_acl_ocr_service_interop.py"

origin="$(git -C "$CAPSTONE_DIR" remote get-url origin 2>/dev/null || echo unknown)"
commit="$(git -C "$CAPSTONE_DIR" log -1 --format='%h %ad %s' --date=short -- poc/acl poc/tests/test_acl_ocr_service_interop.py)"
branch="$(git -C "$CAPSTONE_DIR" branch --show-current)"
dirty=""
[[ -n "$(git -C "$CAPSTONE_DIR" status --porcelain -- poc/acl poc/tests/test_acl_ocr_service_interop.py)" ]] \
  && dirty="
**The monolith's working tree had uncommitted changes in these paths when this was copied.**"

cat >"$VENDOR/SOURCE.md" <<MD
# Vendored from capstone-paperless-ngx

Do not edit: refresh with \`scripts/e2e-sync.sh\` and commit the result. See
\`docs/e2e-and-load.md\` for why this copy exists.

- repository: \`$origin\`
- branch when copied: \`$branch\`
- last commit touching these paths: \`$commit\`
- copied on: $(date -u +%Y-%m-%d)
- files: \`paperless_ocr_acl/\` (from \`poc/acl/src/\`) and \`test_acl_ocr_service_interop.py\`
  (from \`poc/tests/\`); the hash of each is in \`SOURCE.sha256\`
$dirty
MD

(cd "$VENDOR" && find paperless_ocr_acl test_acl_ocr_service_interop.py -type f | LC_ALL=C sort | xargs sha256sum >SOURCE.sha256)
echo "vendored from $CAPSTONE_DIR ($commit)"
cat "$VENDOR/SOURCE.sha256"
