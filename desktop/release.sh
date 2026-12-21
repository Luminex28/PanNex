#!/usr/bin/env bash
# Publish the built desktop files as a GitHub Release, which the download page (docs/index.html) links to.
#
# One-time setup:  sudo pacman -S github-cli  &&  gh auth login
# Then:            ./build.sh all  &&  ./release.sh
#
# Push your commits first: the release tag is made from main on GitHub.
set -euo pipefail
cd "$(dirname "$0")"
REPO="Luminex28/PanNex"
V=$(node -p "require('./package.json').version")
FILES=("PanNex-$V-x86_64.AppImage" "PanNex-$V-amd64.deb" "PanNex-$V-x64.pacman" "PanNex-Portable-$V-x64.exe" "PanNex-$V-x64.zip")

for f in "${FILES[@]}"; do
  [ -f "dist/$f" ] || { echo "Missing dist/$f. Run ./build.sh all first." >&2; exit 1; }
done
(cd dist && sha256sum "${FILES[@]}" > "SHA256SUMS-$V.txt")

if gh release view "v$V" --repo "$REPO" >/dev/null 2>&1; then
  echo "v$V already exists: replacing its files."
  gh release upload "v$V" "${FILES[@]/#/dist/}" "dist/SHA256SUMS-$V.txt" --repo "$REPO" --clobber
else
  gh release create "v$V" "${FILES[@]/#/dist/}" "dist/SHA256SUMS-$V.txt" --repo "$REPO" --target main \
    --title "PanNex $V" --notes "Desktop app for Linux and Windows. Download page: https://luminex28.github.io/PanNex/

- Arch Linux: \`sudo pacman -U PanNex-$V-x64.pacman\`
- Ubuntu / Debian: \`sudo apt install ./PanNex-$V-amd64.deb\`
- Any Linux: the AppImage (make it executable, then run it)
- Windows: PanNex-Portable-$V-x64.exe (unsigned: choose More info, then Run anyway) or the .zip

Check a download with \`sha256sum -c SHA256SUMS-$V.txt\`."
fi
echo "Done: https://github.com/$REPO/releases/tag/v$V"
