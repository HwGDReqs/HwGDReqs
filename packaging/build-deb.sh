#!/usr/bin/env bash
set -euo pipefail

pkgname=hwgdreqs
pkgver=$(sed -n 's/^pkgver=//p' PKGBUILD | tr -d '\r')
pkgrel=$(sed -n 's/^pkgrel=//p' PKGBUILD | tr -d '\r')
arch=$(dpkg --print-architecture)
pip_deps=(pytchat curl_cffi)
root=$(mktemp -d)
wheels=$(mktemp -d)
trap 'rm -rf "$root" "$wheels"' EXIT
chmod 755 "$root"
site="$root/usr/lib/python3/dist-packages"

python3 -m build --wheel --no-isolation --outdir "$wheels"
python3 -m pip install --target="$site" --no-deps --no-compile "$wheels"/*.whl "${pip_deps[@]}"
rm -rf "$site/bin"
install -d "$root/usr/bin" "$root/DEBIAN"
cat > "$root/usr/bin/hwgdreqs" <<'LAUNCHER'
#!/usr/bin/python3
import sys
from hwgdreqs.main import main
sys.exit(main())
LAUNCHER
chmod 755 "$root/usr/bin/hwgdreqs"
install -Dm644 hwgdreqs.desktop "$root/usr/share/applications/hwgdreqs.desktop"
install -Dm644 assets/logo.png "$root/usr/share/icons/hicolor/256x256/apps/hwgdreqs.png"
install -Dm644 assets/logo.png "$root/usr/share/pixmaps/hwgdreqs.png"
cat > "$root/DEBIAN/control" <<CONTROL
Package: $pkgname
Version: $pkgver-$pkgrel
Architecture: $arch
Maintainer: MalikHw47 <noreply@github.com>
Section: games
Priority: optional
Homepage: https://github.com/HwGDReqs/HwGDReqs
Depends: python3, python3-pyside6.qtcore, python3-pyside6.qtgui, python3-pyside6.qtwidgets, python3-pyside6.qtnetwork, python3-requests, python3-cryptography, yt-dlp, python3-keyring, python3-qrcode, python3-websockets, python3-pip, python3-httpx, python3-h2, python3-cffi-backend, python3-certifi
Recommends: python3-zeroconf, libqt6svg6
Description: Geometry Dash level request manager for streamers
CONTROL
mkdir -p dist
dpkg-deb --build --root-owner-group "$root" "dist/${pkgname}_${pkgver}-${pkgrel}_${arch}.deb"