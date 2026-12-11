# Restores an encrypted Miso Chat backup into an empty folder.
# Usage: python restore_backup.py BACKUP_FILE TARGET_FOLDER
# A data backup restores the data, characters and settings. A full backup also restores the server code.
# After restoring, install requirements.txt in that folder and start the app there.
import getpass
import os
import shutil
import sys
import tarfile
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from web import secure  # noqa: E402


def _safe_dest(target_real, name):
    # Reject absolute paths, drive letters, backslashes, null bytes and traversal segments on any OS.
    if not name or "\x00" in name or "\\" in name or name.startswith("/"):
        return None
    if os.path.splitdrive(name)[0] or (len(name) >= 2 and name[1] == ":"):
        return None
    parts = name.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    dest = os.path.realpath(os.path.join(target_real, *parts))
    try:
        if os.path.commonpath([target_real, dest]) != target_real or dest == target_real:
            return None
    except ValueError:
        return None
    return dest


def main(argv):
    if len(argv) != 3:
        print("Usage: python restore_backup.py BACKUP_FILE TARGET_FOLDER")
        return 2
    src, target = argv[1], os.path.abspath(argv[2])
    if not os.path.isfile(src):
        print("Backup file not found: " + src)
        return 1
    if os.path.isdir(target) and os.listdir(target):
        print("The target folder is not empty. Choose an empty folder.")
        return 1
    password = getpass.getpass("Backup password: ")
    os.makedirs(target, exist_ok=True)
    target_real = os.path.realpath(target)
    fd, tar_path = tempfile.mkstemp(prefix="miso-restore-", suffix=".tar")
    os.close(fd)
    count = 0
    try:
        try:
            secure.decrypt_archive_to_file(password, src, tar_path)
        except secure.SecureError as err:
            print(str(err))
            return 1
        with tarfile.open(tar_path, mode="r") as tar:
            for member in tar.getmembers():
                if not member.isfile() or member.name == "MANIFEST.json":
                    continue
                dest = _safe_dest(target_real, member.name)
                if dest is None:
                    print("Refused a file with an unsafe path: " + member.name)
                    return 1
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                extracted = tar.extractfile(member)
                if extracted is None:
                    continue
                with extracted, open(dest, "wb") as out_f:
                    shutil.copyfileobj(extracted, out_f)
                count += 1
    finally:
        try:
            os.unlink(tar_path)
        except OSError:
            pass
    print(f"Restored {count} files into {target}.")
    print("Next: pip install -r requirements.txt in that folder, then start the app from there.")
    print("Keep MISO_SECRET_KEY in .env: two-factor sign-in cannot open its secrets without it.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
