%global debug_package %{nil}
%global __brp_strip %{nil}
%global __brp_check_rpaths %{nil}
# Dependencies are listed by hand below, as in PKGBUILD
%global __requires_exclude ^python.*dist
%global __provides_exclude ^python.*dist

Name: hwgdreqs
Version: %{pkgver}
Release: 1%{?dist}
Summary: Geometry Dash level request manager for streamers
License: GPL-3.0-only
URL: https://github.com/HwGDReqs/HwGDReqs

BuildRequires: python3-devel
BuildRequires: python3-build
BuildRequires: python3-wheel
BuildRequires: python3-pip
BuildRequires: python3-hatchling

Requires: python(abi) = %{python3_version}
Requires: python3-pyside6
Requires: python3-requests
Requires: python3-cryptography
Requires: yt-dlp
Requires: python3-keyring
Requires: python3-qrcode
Requires: python3-websockets
Requires: python3-pip
Requires: python3-httpx
Requires: python3-h2
Requires: python3-cffi
Requires: python3-certifi
Requires: python3-zeroconf
Requires: qt6-qtsvg

%description
Geometry Dash level request manager for streamers

%build
cd "%{srcroot}"
python3 -m build --wheel --no-isolation --outdir "%{_builddir}/wheels"

%install
site="%{buildroot}%{python3_sitearch}"
# pytchat and curl_cffi are PKGBUILD's _pip_deps
python3 -m pip install --target="$site" --no-deps --no-compile %{_builddir}/wheels/*.whl pytchat curl_cffi
rm -rf "$site/bin"
install -d %{buildroot}%{_bindir}
cat > %{buildroot}%{_bindir}/hwgdreqs <<'LAUNCHER'
#!/usr/bin/python3
import sys
from hwgdreqs.main import main
sys.exit(main())
LAUNCHER
chmod 755 %{buildroot}%{_bindir}/hwgdreqs
cd "%{srcroot}"
install -Dm644 hwgdreqs.desktop %{buildroot}%{_datadir}/applications/hwgdreqs.desktop
install -Dm644 assets/logo.png %{buildroot}%{_datadir}/icons/hicolor/256x256/apps/hwgdreqs.png
install -Dm644 assets/logo.png %{buildroot}%{_datadir}/pixmaps/hwgdreqs.png
%files
%{_bindir}/hwgdreqs
%{python3_sitearch}/*
%{_datadir}/applications/hwgdreqs.desktop
%{_datadir}/icons/hicolor/256x256/apps/hwgdreqs.png
%{_datadir}/pixmaps/hwgdreqs.png
