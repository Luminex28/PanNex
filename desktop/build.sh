#!/usr/bin/env bash
# Builds the PanNex desktop app. Output goes to desktop/dist/.
#   ./build.sh linux     AppImage (any distro), .deb (Debian/Ubuntu/Mint), .pacman (Arch/Omarchy/Manjaro),
#                        and .rpm (Fedora/openSUSE) when rpmbuild is installed
#   ./build.sh windows   portable .exe and .zip; plus a Setup .exe (installer with Start menu and desktop shortcuts)
#                        when Wine is installed or when run on Windows
#   ./build.sh all       both
# Needs: node + npm, curl, tar. Python is NOT needed on the build machine or the user's machine: a portable
# CPython (python-build-standalone) is bundled inside the app. Windows builds work from Linux.
# PANNEX_ARCH=x86_64 (default) or aarch64.
set -euo pipefail
cd "$(dirname "$0")"
REPO="$(cd .. && pwd)"
PLATFORM="${1:-linux}"

PBS_TAG=20261124
PY_VER=3.12.16
PY_MM=${PY_VER%.*}
ARCH="${PANNEX_ARCH:-x86_64}"
case "$ARCH" in x86_64) EB_ARCH=x64 ;; aarch64) EB_ARCH=arm64 ;; *) echo "Unsupported PANNEX_ARCH=$ARCH" >&2; exit 1 ;; esac

# sha256 of each python-build-standalone archive we use (from the release's published digests)
declare -A PBS_SHA=(
  [x86_64-unknown-linux-gnu]=7e1adaea26c959d13aa1120be1ae62a1ea1bb52adcb382679fffe9217e22adff
  [aarch64-unknown-linux-gnu]=518e24b37e356775d82d5609cd9d48e27e211381a39ae416381ba696bf76c25c
  [x86_64-pc-windows-msvc]=96694b50dcfde13d56e40346ddaa552a9cd650290e9b933cecf83c1d82226960
  [aarch64-pc-windows-msvc]=005f88ec67b0821df5e90406b561c7698a9fba8387c1e5298a862b6639ad65b9
)

# fetch_python <triple> <dest dir>: download (cached, checksum-verified) and unpack to <dest>/python
fetch_python() {
  local triple=$1 dest=$2
  local file="cpython-${PY_VER}+${PBS_TAG}-${triple}-install_only_stripped.tar.gz"
  local url="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_TAG}/${file/+/%2B}"
  mkdir -p .cache "$dest"
  if [ ! -f ".cache/$file" ]; then
    echo "==> Downloading portable Python $PY_VER ($triple)"
    curl -fL --retry 3 -o ".cache/$file.part" "$url"
    mv ".cache/$file.part" ".cache/$file"
  fi
  echo "${PBS_SHA[$triple]}  .cache/$file" | sha256sum -c --quiet
  tar -xzf ".cache/$file" -C "$dest"
}

# The build machine's own copy of the same Python version: runs pip and byte-compiles for every target.
HOST_PY=.cache/host/python/bin/python3
if [ ! -x "$HOST_PY" ]; then
  rm -rf .cache/host
  fetch_python "$(uname -m)-unknown-linux-gnu" .cache/host
fi

copy_app() {  # copy_app <app dir>
  mkdir -p "$1"
  cp "$REPO"/{app,web,accounts,split_routes,ai,analytics,db,db_split,mailer,money,statement}.py server.py "$1/"
  cp -r "$REPO/templates" "$REPO/static" "$1/"
}

prepare_linux() {
  echo "==> Preparing bundled Python (Linux $ARCH)"
  rm -rf build/backend && mkdir -p build/backend
  fetch_python "${ARCH}-unknown-linux-gnu" build/backend
  local lib=build/backend/python/lib/python$PY_MM
  if [ "$ARCH" = "$(uname -m)" ]; then
    build/backend/python/bin/python3 -m pip install --quiet --disable-pip-version-check --no-cache-dir -r requirements.txt
  else
    "$HOST_PY" -m pip install --quiet --disable-pip-version-check --no-cache-dir --only-binary=:all: \
      --platform "manylinux2014_$ARCH" --python-version "$PY_MM" --implementation cp --target "$lib/site-packages" -r requirements.txt
  fi
  rm -rf "$lib"/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3} "$lib"/site-packages/pip* \
         build/backend/python/lib/{tcl,tk,itcl,thread}* build/backend/python/share build/backend/python/include \
         build/backend/python/bin/pip*
  find build/backend/python -name "__pycache__" -prune -exec rm -rf {} +
  copy_app build/backend/app
  "$HOST_PY" -m compileall -q -j 0 build/backend/app "$lib" >/dev/null
}

prepare_windows() {
  local triple; triple="$( [ "$ARCH" = x86_64 ] && echo x86_64 || echo aarch64 )-pc-windows-msvc"
  local plat; plat="$( [ "$ARCH" = x86_64 ] && echo win_amd64 || echo win_arm64 )"
  echo "==> Preparing bundled Python (Windows $ARCH)"
  rm -rf build/backend && mkdir -p build/backend
  fetch_python "$triple" build/backend
  local lib=build/backend/python/Lib
  # Windows wheels, fetched by the Linux copy of the same Python version
  "$HOST_PY" -m pip install --quiet --disable-pip-version-check --no-cache-dir --only-binary=:all: \
    --platform "$plat" --python-version "$PY_MM" --implementation cp --target "$lib/site-packages" -r requirements.txt
  rm -rf "$lib"/{test,idlelib,tkinter,turtledemo,ensurepip,lib2to3} "$lib"/site-packages/pip* \
         build/backend/python/tcl build/backend/python/include build/backend/python/Scripts "$lib/site-packages/bin" \
         build/backend/python/DLLs/{_tkinter.pyd,tcl86t.dll,tk86t.dll}
  find build/backend/python -name "__pycache__" -prune -exec rm -rf {} +
  copy_app build/backend/app
  "$HOST_PY" -m compileall -q -j 0 build/backend/app "$lib" >/dev/null
  test -f build/backend/python/python.exe
}

smoke_test() {  # the bundled packages import with the same Python version (pure-Python check for Windows)
  PYTHONPATH="build/backend/app:$1" "$HOST_PY" -s -c "import flask, waitress, requests, tzdata, dotenv; print('   imports ok')"
}

[ -d node_modules ] || npm ci --no-audit --no-fund || npm install --no-audit --no-fund

build_linux() {
  prepare_linux
  smoke_test build/backend/python/lib/python$PY_MM/site-packages
  local targets=(AppImage deb pacman)
  if command -v rpmbuild >/dev/null; then targets+=(rpm); else echo "(rpmbuild not found: skipping .rpm)"; fi
  echo "==> Building Linux packages: ${targets[*]}"
  npx electron-builder --linux "${targets[@]}" "--$EB_ARCH" --publish never
}

build_windows() {
  prepare_windows
  smoke_test build/backend/python/Lib/site-packages
  # The Setup installer needs Wine on Linux (electron-builder runs it once to create the uninstaller);
  # the portable .exe and the .zip do not. On Windows itself everything builds natively.
  local targets=(portable zip)
  if [ "$(uname -s)" != Linux ] || command -v wine >/dev/null; then targets=(nsis "${targets[@]}"); else echo "(wine not found: skipping the Setup installer)"; fi
  echo "==> Building Windows packages: ${targets[*]}"
  npx electron-builder --win "${targets[@]}" "--$EB_ARCH" --publish never
}

case "$PLATFORM" in
  linux) build_linux ;;
  windows|win) build_windows ;;
  all) build_linux; build_windows ;;
  *) echo "Usage: $0 [linux|windows|all]" >&2; exit 1 ;;
esac
ls -lh dist/*.{AppImage,deb,pacman,rpm,exe} 2>/dev/null || true
