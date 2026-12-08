#!/usr/bin/env bash
# Assemble a relocatable UCRT64 runtime. Run in a clean MSYS2 UCRT64 environment.
set -euo pipefail
[[ "${MSYSTEM:-}" == UCRT64 ]] || { echo "Use the MSYS2 UCRT64 shell" >&2; exit 1; }
cd "$(dirname "$0")/../.."
root=$PWD
bundle="$root/dist/GnomeTree"
# Never remove arbitrary caller-provided paths.
rm -rf -- "$bundle"
mkdir -p "$bundle"/{bin,lib,share,etc}
prefix=$MINGW_PREFIX
cp "$prefix"/bin/*.dll "$prefix"/bin/python.exe "$prefix"/bin/pythonw.exe "$prefix"/bin/gdk-pixbuf-query-loaders.exe "$bundle/bin/"
for item in "$prefix"/lib/python3.* "$prefix"/lib/{girepository-1.0,gio,gdk-pixbuf-2.0,gtk-4.0,pkcs11}; do
    [[ ! -d "$item" ]] || cp -a "$item" "$bundle/lib/"
done
# Include schemas, themes, codecs' data, locale, font and TLS trust resources, and licenses.
for name in glib-2.0 icons themes locale gtk-4.0 poppler mime fontconfig p11-kit ca-certificates licenses; do
    [[ ! -d "$prefix/share/$name" ]] || cp -a "$prefix/share/$name" "$bundle/share/"
done
for name in fonts ssl pki pkcs11; do
    [[ ! -d "$prefix/etc/$name" ]] || cp -a "$prefix/etc/$name" "$bundle/etc/"
done
cp -a gnometree "$bundle/"
cp packaging/windows/launcher.pyw packaging/windows/GnomeTree.cmd "$bundle/"
cp LICENSE "$bundle/LICENSE-GnomeTree.txt"
pacman -Q | grep '^mingw-w64-ucrt-x86_64-' > "$bundle/runtime-packages.txt"
printf '%s\n' 'Runtime packages and corresponding source recipes: https://packages.msys2.org/ and https://github.com/msys2/MINGW-packages' > "$bundle/runtime-sources.txt"
find "$bundle" -type d -name __pycache__ -prune -exec rm -rf {} +
# Generate a Windows shortcut icon from the existing GNOME SVG.
python packaging/windows/make-icon.py data/io.github.saulgajda.GnomeTree.svg "$bundle/GnomeTree.ico"
# Never ship a loader cache containing absolute paths to the build host.
find "$bundle/lib/gdk-pixbuf-2.0" -name loaders.cache -delete
echo "Bundle: $bundle"
