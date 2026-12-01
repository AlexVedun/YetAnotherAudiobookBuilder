#!/usr/bin/env bash
set -euo pipefail
root="$(pwd)"
mkdir -p "$root/build"
appdir="$(mktemp -d "$root/build/YAAB.AppDir.XXXXXX")"
trap 'rm -rf -- "$appdir"' EXIT
chmod 755 "$appdir"
install -d "$appdir/usr/bin"
cp -a dist/YAAB/. "$appdir/usr/bin/"
install -m755 packaging/AppRun "$appdir/AppRun"
install -m644 packaging/YAAB.desktop "$appdir/YAAB.desktop"
install -Dm644 packaging/yaab.xml "$appdir/usr/share/mime/packages/yaab.xml"
install -m644 yaab/icon.png "$appdir/yaab.png"
ln -sfn yaab.png "$appdir/.DirIcon"

tools="$root/build/appimage-tools"
mkdir -p "$tools"
cd "$tools"
if [[ ! -f appimagetool ]]; then
    curl -fL --retry 3 https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage -o appimagetool
fi
if [[ ! -f runtime-x86_64 ]]; then
    curl -fL --retry 3 https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64 -o runtime-x86_64
fi
sha256sum -c <<'CHECKSUMS'
ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0  appimagetool
2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d  runtime-x86_64
CHECKSUMS
chmod +x appimagetool
./appimagetool --appimage-extract >/dev/null
ARCH=x86_64 ./squashfs-root/AppRun --runtime-file "$tools/runtime-x86_64" "$appdir" "$root/dist/YAAB-linux-x86_64.AppImage"
