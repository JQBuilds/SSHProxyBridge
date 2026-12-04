#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"
ARCH_RAW="$(uname -m)"
if [[ "$ARCH_RAW" == "arm64" || "$ARCH_RAW" == "aarch64" ]]; then
  ARCH="arm64"
else
  ARCH="x64"
fi

VERSION="$("$PYTHON_BIN" -c 'import version; print(version.APP_VERSION)')"
REPO_SLUG="$("$PYTHON_BIN" -c 'import version; print(version.GITHUB_REPO_SLUG)')"
COMMIT="$(git rev-parse --short HEAD 2>/dev/null || echo local)"
BUILD_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

echo "=== SSH Proxy Bridge macOS Build v${VERSION} (${ARCH}, ${COMMIT}) ==="

# 1. Stamp build-info.json
cat > build-info.json <<EOF
{
  "version": "${VERSION}",
  "buildDate": "${BUILD_DATE}",
  "gitCommit": "${COMMIT}",
  "signed": false,
  "channel": "github",
  "repo": "${REPO_SLUG}"
}
EOF

# 2. Generate .icns icon from assets/bridge-mark.png using native macOS tools
ICONSET_DIR="build/macos/bridge.iconset"
rm -rf build/macos
mkdir -p "$ICONSET_DIR"
for sz in 16 32 128 256 512; do
  sips -z "$sz" "$sz" assets/bridge-mark.png --out "${ICONSET_DIR}/icon_${sz}x${sz}.png" >/dev/null
  sz2=$((sz * 2))
  sips -z "$sz2" "$sz2" assets/bridge-mark.png --out "${ICONSET_DIR}/icon_${sz}x${sz}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET_DIR" -o build/macos/bridge.icns

# 3. Build .app bundle via PyInstaller
"$PYTHON_BIN" -m PyInstaller --noconfirm --clean \
  --distpath build/macos-dist \
  --workpath build/macos-work \
  bridge_macos.spec

APP_BUNDLE="build/macos-dist/SSH Proxy Bridge.app"
if [[ ! -d "$APP_BUNDLE" ]]; then
  echo "ERROR: Missing app bundle at $APP_BUNDLE" >&2
  exit 1
fi

# Ad-hoc sign so macOS Apple Silicon can execute the local bundle cleanly
codesign --force --deep --sign - "$APP_BUNDLE" || true

# 4. Create drag-to-Applications DMG
OUT_DIR="releases/v${VERSION}"
mkdir -p "$OUT_DIR"
DMG_STAGE="build/macos-dmg-stage"
rm -rf "$DMG_STAGE"
mkdir -p "$DMG_STAGE"
cp -R "$APP_BUNDLE" "$DMG_STAGE/"
ln -s /Applications "$DMG_STAGE/Applications"
cp LICENSE CHANGELOG.md docs/INSTALL_MACOS.md "$DMG_STAGE/"

DMG_NAME="SSHProxyBridge-${VERSION}-macOS-${ARCH}.dmg"
DMG_PATH="${OUT_DIR}/${DMG_NAME}"
rm -f "$DMG_PATH"
hdiutil create -volname "SSH Proxy Bridge ${VERSION}" \
  -srcfolder "$DMG_STAGE" \
  -ov -format UDZO \
  "$DMG_PATH"

# 5. Generate checksums & latest-mac-<arch>.yml
SHA256="$(shasum -a 256 "$DMG_PATH" | awk '{print $1}')"
SHA512="$("$PYTHON_BIN" - "$DMG_PATH" <<'PY'
import base64, hashlib, sys
h = hashlib.sha512()
with open(sys.argv[1], 'rb') as f:
    for chunk in iter(lambda: f.read(262144), b''):
        h.update(chunk)
print(base64.b64encode(h.digest()).decode('ascii'))
PY
)"
SIZE_BYTES="$(stat -f%z "$DMG_PATH")"

YML_NAME="latest-mac-${ARCH}.yml"
YML_PATH="${OUT_DIR}/${YML_NAME}"
cat > "$YML_PATH" <<EOF
version: ${VERSION}
files:
  - url: ${DMG_NAME}
    sha512: ${SHA512}
    size: ${SIZE_BYTES}
path: ${DMG_NAME}
sha512: ${SHA512}
releaseDate: '${BUILD_DATE}'
EOF

YML_SHA256="$(shasum -a 256 "$YML_PATH" | awk '{print $1}')"
SUMS_PATH="${OUT_DIR}/SHA256SUMS-macos-${ARCH}.txt"
printf '%s  %s\n%s  %s\n' "$SHA256" "$DMG_NAME" "$YML_SHA256" "$YML_NAME" > "$SUMS_PATH"

echo "=== macOS RELEASE READY: ${DMG_PATH} (${SIZE_BYTES} bytes) ==="
echo "SHA256: ${SHA256}"
