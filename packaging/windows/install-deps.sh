#!/usr/bin/env bash
set -euo pipefail
[[ "${MSYSTEM:-}" == UCRT64 ]] || { echo "Use the MSYS2 UCRT64 shell" >&2; exit 1; }
pacman -S --needed --noconfirm \
  mingw-w64-ucrt-x86_64-python \
  mingw-w64-ucrt-x86_64-python-gobject \
  mingw-w64-ucrt-x86_64-python-cairo \
  mingw-w64-ucrt-x86_64-gtk4 \
  mingw-w64-ucrt-x86_64-libadwaita \
  mingw-w64-ucrt-x86_64-poppler \
  mingw-w64-ucrt-x86_64-libshumate \
  mingw-w64-ucrt-x86_64-glib-networking \
  mingw-w64-ucrt-x86_64-ca-certificates \
  mingw-w64-ucrt-x86_64-adwaita-icon-theme \
  mingw-w64-ucrt-x86_64-librsvg
