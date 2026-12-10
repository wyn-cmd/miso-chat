# Built by packaging/build-server-packages.sh, which supplies srcroot, pkgversion and chlogdate.
Name:           miso-chat
Version:        %{pkgversion}
Release:        1
Summary:        Roleplay chat server with characters, memory and several accounts
License:        MIT
URL:            https://github.com/wyn-cmd/miso-chat
BuildArch:      noarch
AutoReqProv:    no
Requires:       python3 >= 3.11
Requires:       util-linux
Requires(pre):  shadow-utils
Recommends:     tesseract
Recommends:     tesseract-langpack-eng
Suggests:       ffmpeg

# The package holds code only and the Python libraries come from pip after install, so nothing here
# should compile, strip or rewrite files.
%global __os_install_post %{nil}
%global debug_package %{nil}

%description
Miso Chat is a web app that talks to Gemini and, optionally, DeepSeek, a local model server and other
providers. This package runs the server as a systemd service. The Python libraries are installed into
/opt/miso-chat/venv after the package is unpacked, so the computer needs network access when it is
installed or upgraded. ffmpeg adds video backgrounds and theme music. Tesseract adds drafting a character
from a screenshot or scan.

%install
mkdir -p %{buildroot}
cp -a %{srcroot}/. %{buildroot}/
mkdir -p %{buildroot}/var/lib/miso-chat

%pre
getent group miso-chat >/dev/null || groupadd -r miso-chat
getent passwd miso-chat >/dev/null || useradd -r -g miso-chat -d /var/lib/miso-chat -s /sbin/nologin -c "Miso Chat server" miso-chat
exit 0

%post
if ! /usr/lib/miso-chat/setup-venv; then
    echo "miso-chat: the Python environment could not be built. Fix the problem above, then run: sudo /usr/lib/miso-chat/setup-venv" >&2
fi
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload >/dev/null 2>&1 || :
    systemctl try-restart miso-chat.service >/dev/null 2>&1 || :
fi
if [ "$1" = "1" ]; then
    cat <<'EOF'

miso-chat is installed. To start it:
  1. sudo editor /etc/miso-chat/miso-chat.env       (set GEMINI_API_KEY)
  2. sudo systemctl enable --now miso-chat
  3. sudo journalctl -u miso-chat | grep 'one-time password'   (the first admin password, shown once)
  4. open http://127.0.0.1:8000 and sign in as admin
More: /usr/share/doc/miso-chat/INSTALL.md
EOF
fi
exit 0

%preun
if [ "$1" = "0" ] && [ -d /run/systemd/system ]; then
    systemctl stop miso-chat.service >/dev/null 2>&1 || :
    systemctl disable miso-chat.service >/dev/null 2>&1 || :
fi
exit 0

%postun
if [ "$1" = "0" ]; then
    # The Python environment is built after install, so the package does not own it.
    rm -rf /opt/miso-chat/venv
    rmdir /opt/miso-chat 2>/dev/null || :
    echo "miso-chat: the data in /var/lib/miso-chat and the miso-chat user were kept. Delete them yourself if you no longer want them."
fi
if [ -d /run/systemd/system ]; then
    systemctl daemon-reload >/dev/null 2>&1 || :
fi
exit 0

%files
%defattr(-,root,root,-)
/opt/miso-chat
/usr/lib/miso-chat
/usr/bin/miso-chat-unlock
/usr/lib/systemd/system/miso-chat.service
%dir /etc/miso-chat
%config(noreplace) %attr(0600,root,root) /etc/miso-chat/miso-chat.env
%attr(0750,miso-chat,miso-chat) %dir /var/lib/miso-chat
/usr/share/doc/miso-chat

%changelog
* %{chlogdate} Miso Chat <wyn-cmd@users.noreply.github.com> - %{pkgversion}-1
- Packaged release %{pkgversion}
