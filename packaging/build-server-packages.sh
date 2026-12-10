#!/bin/sh
# Builds the server packages from this repository: miso-chat_<version>_all.deb and miso-chat-<version>-1.noarch.rpm.
# Usage: packaging/build-server-packages.sh [output folder]   (default: dist/packages)
# It needs dpkg-deb for the deb and rpmbuild for the rpm, and builds whichever it finds.
set -e
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(dirname "$here")"
out="${1:-$repo/dist/packages}"
version="$(tr -d '\r\n' < "$repo/VERSION")"
src="$here/server"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
root="$work/root"

app="$root/opt/miso-chat"
mkdir -p "$app/client" "$app/web" "$root/usr/lib/miso-chat" "$root/usr/bin" "$root/usr/lib/systemd/system" \
    "$root/etc/miso-chat" "$root/usr/share/doc/miso-chat"

cp "$repo/VERSION" "$repo/LICENSE" "$repo/requirements.txt" "$app/"
cp "$repo"/*.py "$app/"
cp "$repo/client/miso_remote.py" "$app/client/"
cp -r "$repo/web/." "$app/web/"
find "$app" -name __pycache__ -type d -prune -exec rm -rf {} +

install -m 0755 "$src/setup-venv" "$root/usr/lib/miso-chat/setup-venv"
install -m 0755 "$src/miso-chat-unlock" "$root/usr/bin/miso-chat-unlock"
install -m 0644 "$src/miso-chat.service" "$root/usr/lib/systemd/system/miso-chat.service"
install -m 0600 "$src/miso-chat.env" "$root/etc/miso-chat/miso-chat.env"
install -m 0644 "$repo/docs/PACKAGES.md" "$root/usr/share/doc/miso-chat/INSTALL.md"
install -m 0644 "$repo/LICENSE" "$root/usr/share/doc/miso-chat/copyright"
gzip -9n -c "$repo/CHANGELOG.md" > "$root/usr/share/doc/miso-chat/changelog.gz"

# Folders 0755, files 0644 unless set above, so a build does not depend on the builder's umask.
find "$app" -type d -exec chmod 0755 {} +
find "$app" -type f -exec chmod 0644 {} +

mkdir -p "$out"

if command -v dpkg-deb >/dev/null 2>&1; then
    deb="$work/deb"
    mkdir -p "$deb/DEBIAN"
    cp -a "$root/." "$deb/"
    size="$(du -sk "$root" | cut -f1)"
    sed -e "s/@VERSION@/$version/" -e "s/@SIZE@/$size/" "$src/deb/control" > "$deb/DEBIAN/control"
    cp "$src/deb/conffiles" "$deb/DEBIAN/conffiles"
    for s in postinst prerm postrm; do install -m 0755 "$src/deb/$s" "$deb/DEBIAN/$s"; done
    dpkg-deb --root-owner-group -Zxz --build "$deb" "$out/miso-chat_${version}_all.deb"
else
    echo "dpkg-deb not found: the deb was not built"
fi

if command -v rpmbuild >/dev/null 2>&1; then
    top="$work/rpm"
    mkdir -p "$top"
    rpmbuild -bb --target noarch \
        --define "_topdir $top" \
        --define "srcroot $root" \
        --define "pkgversion $version" \
        --define "chlogdate $(LC_ALL=C date +'%a %b %d %Y')" \
        "$src/miso-chat.spec"
    cp "$top"/RPMS/noarch/*.rpm "$out/"
else
    echo "rpmbuild not found: the rpm was not built"
fi

ls -l "$out"
