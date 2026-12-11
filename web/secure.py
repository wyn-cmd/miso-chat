# Two-factor codes and encrypted backups. pyotp does the TOTP maths, cryptography does AES-GCM.
import base64
import hashlib
import hmac
import io
import os
import secrets
import struct
import tarfile
import tempfile
import time

import pyotp
import qrcode
import qrcode.image.svg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ISSUER = "Miso Chat"
TOTP_WINDOW = 1                   # accept the codes just before and after now (30 seconds of clock drift)
BACKUP_MAGIC = b"MISOBK1\n"
BACKUP_MAGIC_V2 = b"MISOBK2\n"
BACKUP_CHUNK_BYTES = 2 * 1024 * 1024  # 2 MB chunks for streaming backups
BACKUP_SCRYPT = (2 ** 15, 8, 1)   # backups are rare, so a slower derivation is fine
SCRYPT_MAXMEM = 128 * 1024 * 1024  # OpenSSL's default 32 MB cap is too small for these costs


class SecureError(ValueError):
    pass


# ---- server key: encrypts 2FA secrets at rest. It lives in .env. A backup includes .env, so the
# backup password protects the key too.

def server_key(env_value):
    if not env_value:
        raise SecureError("MISO_SECRET_KEY is not set in .env, so two-factor secrets cannot be encrypted.")
    try:
        raw = base64.urlsafe_b64decode(env_value.encode("ascii") + b"=" * (-len(env_value) % 4))
    except ValueError:
        raw = b""
    if len(raw) != 32:
        raise SecureError("MISO_SECRET_KEY must be 32 random bytes, base64 encoded.")
    return raw


def new_server_key():
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")


def seal(key, plaintext, aad=b""):
    nonce = secrets.token_bytes(12)
    return base64.b64encode(nonce + AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), aad)).decode("ascii")


def open_sealed(key, token, aad=b""):
    try:
        raw = base64.b64decode(token.encode("ascii"))
        return AESGCM(key).decrypt(raw[:12], raw[12:], aad).decode("utf-8")
    except (ValueError, InvalidTag):
        raise SecureError("The sealed value could not be opened.") from None


# ---- TOTP

def new_totp_secret():
    return pyotp.random_base32()


def provisioning_uri(secret, username):
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=ISSUER)


def qr_svg(uri):
    # SVG, so no image library is needed; the page embeds it directly.
    img = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode("utf-8")


def check_code(secret, code, last_step=None):
    # Returns (ok, step). A step that was already used is refused, so each code works once.
    code = (code or "").replace(" ", "")
    if not (code.isdigit() and len(code) == 6):
        return False, last_step
    totp = pyotp.TOTP(secret)
    now = time.time()
    for drift in range(-TOTP_WINDOW, TOTP_WINDOW + 1):
        t = now + drift * totp.interval
        if hmac.compare_digest(totp.at(t), code):
            step = int(t // totp.interval)
            if last_step is not None and step <= last_step:
                return False, last_step
            return True, step
    return False, last_step


# ---- backups: a tar archive, encrypted with a key derived from the backup password

def derive_backup_key(password, salt):
    n, r, p = BACKUP_SCRYPT
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32, maxmem=SCRYPT_MAXMEM)


def backup_verifier(password):
    # Stored once, so the backup password can be checked without storing it.
    salt = secrets.token_bytes(16)
    return base64.b64encode(salt + derive_backup_key(password, salt)).decode("ascii")


def check_backup_verifier(password, verifier):
    raw = base64.b64decode(verifier.encode("ascii"))
    salt, want = raw[:16], raw[16:]
    return hmac.compare_digest(derive_backup_key(password, salt), want)


def encrypt_archive(password, entries, manifest):
    # entries: [(arcname, bytes or a file path)]. manifest: text stored as MANIFEST.json, first in the archive.
    # Output: magic, salt, nonce, then the ciphertext of the tar archive.
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        mdata = manifest.encode("utf-8")
        info = tarfile.TarInfo("MANIFEST.json")
        info.size = len(mdata)
        info.mtime = int(time.time())
        tar.addfile(info, io.BytesIO(mdata))
        for name, src in entries:
            if isinstance(src, (bytes, bytearray)):
                info = tarfile.TarInfo(name)
                info.size = len(src)
                info.mtime = int(time.time())
                tar.addfile(info, io.BytesIO(bytes(src)))
            else:
                tar.add(src, arcname=name, recursive=False)
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    body = AESGCM(derive_backup_key(password, salt)).encrypt(nonce, buf.getvalue(), BACKUP_MAGIC)
    return BACKUP_MAGIC + salt + nonce + body


def _chunk_nonce(base_nonce, index):
    # Derive a unique 12-byte nonce per chunk by XORing the chunk counter into the last 8 bytes.
    tail = int.from_bytes(base_nonce[4:], "big") ^ index
    return base_nonce[:4] + tail.to_bytes(8, "big")


def encrypt_archive_to_file(password, entries, manifest, out_path):
    # Stream-writes a tar archive into a temp file, then encrypts it in 2 MB AES-GCM chunks (MISOBK2).
    # Keeps peak RAM bounded to a few megabytes regardless of archive size.
    salt = secrets.token_bytes(16)
    base_nonce = secrets.token_bytes(12)
    aead = AESGCM(derive_backup_key(password, salt))
    tar_fd, tar_path = tempfile.mkstemp(prefix="miso-tar-", suffix=".tmp", dir=os.path.dirname(out_path) or None)
    try:
        with os.fdopen(tar_fd, "wb") as tf:
            with tarfile.open(fileobj=tf, mode="w") as tar:
                mdata = manifest.encode("utf-8")
                info = tarfile.TarInfo("MANIFEST.json")
                info.size = len(mdata)
                info.mtime = int(time.time())
                tar.addfile(info, io.BytesIO(mdata))
                for name, src in entries:
                    if isinstance(src, (bytes, bytearray)):
                        info = tarfile.TarInfo(name)
                        info.size = len(src)
                        info.mtime = int(time.time())
                        tar.addfile(info, io.BytesIO(bytes(src)))
                    else:
                        tar.add(src, arcname=name, recursive=False)
        with open(tar_path, "rb") as src_f, open(out_path, "wb") as dst_f:
            dst_f.write(BACKUP_MAGIC_V2)
            dst_f.write(salt)
            dst_f.write(base_nonce)
            idx = 0
            while True:
                chunk = src_f.read(BACKUP_CHUNK_BYTES)
                if not chunk:
                    break
                aad = BACKUP_MAGIC_V2 + struct.pack(">Q", idx)
                ct = aead.encrypt(_chunk_nonce(base_nonce, idx), chunk, aad)
                dst_f.write(struct.pack(">I", len(ct)))
                dst_f.write(ct)
                idx += 1
            # Zero-length final sentinel authenticated with the final chunk index to detect truncation.
            end_aad = BACKUP_MAGIC_V2 + b"END" + struct.pack(">Q", idx)
            end_tag = aead.encrypt(_chunk_nonce(base_nonce, idx), b"", end_aad)
            dst_f.write(struct.pack(">I", 0))
            dst_f.write(end_tag)
    finally:
        try:
            os.unlink(tar_path)
        except OSError:
            pass


def decrypt_archive_to_file(password, in_path, tar_path):
    # Decrypts either a legacy MISOBK1 or streaming MISOBK2 backup file into a plain tar file on disk.
    with open(in_path, "rb") as f:
        magic = f.read(len(BACKUP_MAGIC))
        if magic == BACKUP_MAGIC:
            salt = f.read(16)
            nonce = f.read(12)
            body = f.read()
            if len(salt) != 16 or len(nonce) != 12:
                raise SecureError("The backup file is truncated.")
            try:
                plain = AESGCM(derive_backup_key(password, salt)).decrypt(nonce, body, BACKUP_MAGIC)
            except InvalidTag:
                raise SecureError("Wrong backup password, or the file was changed.") from None
            with open(tar_path, "wb") as out_f:
                out_f.write(plain)
            return
        if magic != BACKUP_MAGIC_V2:
            raise SecureError("This is not a Miso Chat backup.")
        salt = f.read(16)
        base_nonce = f.read(12)
        if len(salt) != 16 or len(base_nonce) != 12:
            raise SecureError("The backup file is truncated.")
        aead = AESGCM(derive_backup_key(password, salt))
        idx = 0
        with open(tar_path, "wb") as out_f:
            while True:
                hdr = f.read(4)
                if len(hdr) != 4:
                    raise SecureError("The backup file is truncated.")
                (ct_len,) = struct.unpack(">I", hdr)
                if ct_len == 0:
                    end_tag = f.read(16)
                    if len(end_tag) != 16 or f.read(1):
                        raise SecureError("Wrong backup password, or the file was changed.")
                    end_aad = BACKUP_MAGIC_V2 + b"END" + struct.pack(">Q", idx)
                    try:
                        aead.decrypt(_chunk_nonce(base_nonce, idx), end_tag, end_aad)
                    except InvalidTag:
                        raise SecureError("Wrong backup password, or the file was changed.") from None
                    break
                if ct_len > BACKUP_CHUNK_BYTES + 16:
                    raise SecureError("The backup file is corrupt.")
                ct = f.read(ct_len)
                if len(ct) != ct_len:
                    raise SecureError("The backup file is truncated.")
                aad = BACKUP_MAGIC_V2 + struct.pack(">Q", idx)
                try:
                    out_f.write(aead.decrypt(_chunk_nonce(base_nonce, idx), ct, aad))
                except InvalidTag:
                    raise SecureError("Wrong backup password, or the file was changed.") from None
                idx += 1


def decrypt_archive(password, blob):
    if blob.startswith(BACKUP_MAGIC_V2):
        # Support MISOBK2 in-memory as well for callers using decrypt_archive().
        fd_in, p_in = tempfile.mkstemp(prefix="miso-dec-in-")
        fd_tar, p_tar = tempfile.mkstemp(prefix="miso-dec-tar-")
        os.close(fd_tar)
        try:
            with os.fdopen(fd_in, "wb") as f:
                f.write(blob)
            decrypt_archive_to_file(password, p_in, p_tar)
            out = {}
            with tarfile.open(p_tar, mode="r") as tar:
                for member in tar.getmembers():
                    if member.isfile():
                        out[member.name] = tar.extractfile(member).read()
            return out
        finally:
            for p in (p_in, p_tar):
                try:
                    os.unlink(p)
                except OSError:
                    pass
    if not blob.startswith(BACKUP_MAGIC):
        raise SecureError("This is not a Miso Chat backup.")
    off = len(BACKUP_MAGIC)
    salt, nonce, body = blob[off:off + 16], blob[off + 16:off + 28], blob[off + 28:]
    try:
        plain = AESGCM(derive_backup_key(password, salt)).decrypt(nonce, body, BACKUP_MAGIC)
    except InvalidTag:
        raise SecureError("Wrong backup password, or the file was changed.") from None
    out = {}
    with tarfile.open(fileobj=io.BytesIO(plain), mode="r") as tar:
        for member in tar.getmembers():
            if member.isfile():
                out[member.name] = tar.extractfile(member).read()
    return out


def new_backup_password_ok(password):
    # 12 characters: a backup is only as strong as its password, and scrypt can't rescue a short one.
    return isinstance(password, str) and len(password) >= 12
