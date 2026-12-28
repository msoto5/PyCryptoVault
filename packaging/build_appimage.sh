#!/bin/bash
# Creates the AppImage in dist/. See "AppImage" in docs/development.md
#
#   packaging/build_appimage.sh [version]      For example, 1.2.0
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
version=${1:-0.0.0}
downloads=$root/build/downloads
mkdir -p "$downloads" "$root/dist"
work=$(mktemp -d "$root/build/appimage-XXXXXX")
trap 'rm -rf "$work"' EXIT
app=$work/AppDir
mkdir "$app" "$work/debian"

echo "== Downloads"
fetch() {
    local file=$downloads/${2##*/}
    [ -f "$file" ] || {
        curl -fsSL --retry 5 --retry-all-errors -o "$file.part" "$2"
        mv "$file.part" "$file"
    }
    echo "$1  $file" | sha256sum --check --quiet
}
running=()
while read -r hash address; do
    fetch "$hash" "$address" &
    running+=($!)
done < <(grep -v -e '^#' -e '^$' "$root/packaging/downloads.txt")
for process in "${running[@]}"; do
    wait "$process"
done

echo "== Python"
tar -xzf "$downloads"/cpython-*.tar.gz -C "$app"
python=$app/python/bin/python3.13
packages=$app/python/lib/python3.13/site-packages
"$python" -I -m pip install --quiet --disable-pip-version-check --no-compile \
    --only-binary :all: -r "$root/requirements-gui.txt"
"$python" -I -m pip check

echo "== Remove what is not used"
cd "$app/python"
"$python" -I -m pip uninstall --quiet --yes pip
find bin -mindepth 1 ! -name python3.13 -delete
rm -r include share
cd lib
find . -maxdepth 1 -mindepth 1 ! -name python3.13 ! -name 'libncursesw*' -exec rm -r {} +
cd python3.13
rm -r config-3.13-* ensurepip idlelib pydoc_data tkinter turtledemo turtle.py
find lib-dynload -name '_tkinter*' -delete
# The Google library describes hundreds of services, but only Drive is used
find "$packages/googleapiclient/discovery_cache/documents" -type f ! -name drive.v3.json -delete

cd "$packages/PySide6"
find . -maxdepth 1 -type f ! -name '*.py' ! -name 'libpyside6.abi3*' \
    ! -name 'Qt[CGWNDS]*.abi3.so' -delete
rm QtConcurrent.abi3.so QtDesigner.abi3.so QtSql.abi3.so QtSvgWidgets.abi3.so
rm -r doc glue include lib scripts support typesystems
rm -r Qt/libexec Qt/metatypes Qt/qml Qt/translations
cd Qt/lib
find . -maxdepth 1 -type f \
    ! -name 'libicu*' ! -name 'libQt6Core.*' ! -name 'libQt6DBus.*' \
    ! -name 'libQt6Gui.*' ! -name 'libQt6Network.*' ! -name 'libQt6OpenGL.*' \
    ! -name 'libQt6Svg.*' ! -name 'libQt6WaylandClient.*' \
    ! -name 'libQt6Widgets.*' ! -name 'libQt6WlShellIntegration.*' \
    ! -name 'libQt6XcbQpa.*' -delete
cd ../plugins
rm -r designer egldeviceintegrations generic networkinformation printsupport \
    qmltooling sqldrivers tls vectorimageformats wayland-graphics-integration-server
find platforms -type f ! -name 'libqwayland*' ! -name libqxcb.so ! -name libqoffscreen.so -delete
rm -f platforminputcontexts/libqtvirtualkeyboardplugin.so imageformats/libqpdf.so

echo "== Libraries of the system"
for package in "$downloads"/*.deb; do
    dpkg-deb -x "$package" "$work/debian"
done
libraries=$work/debian/usr/lib/x86_64-linux-gnu
cp -P "$libraries"/libxcb-*.so.* "$packages/PySide6/Qt/lib"
mkdir -p "$app/keyboard" "$app/xclip/lib"
# Apart, because they are only used if the system does not have them
cp -P "$libraries"/libxkbcommon*.so.* "$libraries"/libxcb-xkb.so.* "$app/keyboard"
cp -P "$libraries"/lib{Xmu,Xt,SM,ICE,bsd}.so.* "$app/xclip/lib"
find "$work/debian" -name 'libmd.so.*' -exec cp -P {} "$app/xclip/lib" \;
cp "$work/debian/usr/bin/xclip" "$app/xclip/xclip-program"
install -m 755 "$root/packaging/xclip" "$app/xclip/xclip"

echo "== PyCryptoVault"
mkdir "$app/src" "$app/licenses"
# Only the files in git: there may be private ones in the folder
git -C "$root" ls-files -z src | (cd "$root" && xargs -0 cp --parents -t "$app")
echo "$version" > "$app/version"
install -m 755 "$root/packaging/AppRun" "$app/AppRun"
cp "$root/packaging/pycryptovault.desktop" "$root/src/gui/pycryptovault.svg" "$app"
ln -s pycryptovault.svg "$app/.DirIcon"
cp "$root/LICENSE" "$root/packaging/THIRD_PARTY.md" "$app/licenses"
cp /usr/share/common-licenses/{GPL-2,GPL-3,LGPL-3} "$app/licenses"
for folder in "$work"/debian/usr/share/doc/*/; do
    cp "$folder/copyright" "$app/licenses/$(basename "$folder").txt"
done
# The AppImage is read-only, so Python cannot save the compiled code later
"$python" -I -m compileall -q -j 0 --invalidation-mode unchecked-hash \
    "$app/python/lib/python3.13" "$app/src"

echo "== AppImage"
name=PyCryptoVault-$version-x86_64.AppImage
cp "$downloads/appimagetool-x86_64.AppImage" "$work/appimagetool"
chmod +x "$work/appimagetool"
TMPDIR=$work ARCH=x86_64 "$work/appimagetool" --appimage-extract-and-run --no-appstream \
    --runtime-file "$downloads/runtime-x86_64" "$app" "$work/$name" > "$work/log" 2>&1 \
    || { cat "$work/log"; exit 1; }
mv "$work/$name" "$root/dist/$name"
tar -cf "$root/dist/xclip-source.tar" -C "$downloads" \
    xclip_0.13.orig.tar.gz xclip_0.13-2.debian.tar.xz
cd "$root/dist"
sha256sum "$name" xclip-source.tar > SHA256SUMS
ls -lh "$root/dist"
