import io
import re
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from cryptography.fernet import Fernet

ALLOWED_EXTENSIONS = {".yml", ".yaml", ".json", ".sql", ".md"}

_SECRET_PATTERNS = [
    re.compile(r"(?i)(password|passwd|secret|api[_-]?key|token|private[_-]?key)\s*[:=]\s*\S+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(ghp|gho|glpat|sk)-[A-Za-z0-9_\-]{12,}\b"),
]


class SecurityValidationError(ValueError):
    """Raised when an uploaded file or archive violates security boundaries."""


def encrypt_secret(plaintext: str, key: str) -> str:
    if not key:
        raise SecurityValidationError("OCTOPUS_ENCRYPTION_KEY is required to encrypt credentials.")
    return Fernet(key.encode("utf-8")).encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str, key: str) -> str:
    if not key:
        raise SecurityValidationError("OCTOPUS_ENCRYPTION_KEY is required to decrypt credentials.")
    return Fernet(key.encode("utf-8")).decrypt(ciphertext.encode("utf-8")).decode("utf-8")


def redact_secrets(text: str) -> str:
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def safe_load_yaml(raw_bytes: bytes, *, max_bytes: int = 5 * 1024 * 1024) -> Any:
    if len(raw_bytes) > max_bytes:
        raise SecurityValidationError(f"YAML file exceeds size limit ({max_bytes} bytes).")
    text = raw_bytes.decode("utf-8", errors="replace")
    return yaml.safe_load(text)


def sanitize_relative_path(raw_name: str) -> str:
    normalized = raw_name.replace("\\", "/").lstrip("/")
    posix = PurePosixPath(normalized)
    if posix.is_absolute() or ".." in posix.parts:
        raise SecurityValidationError(f"Unsafe path detected (path traversal blocked): {raw_name}")
    parts = [p for p in posix.parts if p not in ("", ".")]
    if not parts:
        raise SecurityValidationError(f"Empty path after normalization: {raw_name}")
    return "/".join(parts)


def validate_local_directory(raw_path: str, allowed_roots: list[Path]) -> Path:
    """Validate that a local server path is inside configured read-only roots."""
    if not allowed_roots:
        raise SecurityValidationError(
            "Local directory scanning is disabled. "
            "Configure OCTOPUS_ALLOWED_LOCAL_ROOTS on the server first."
        )
    if not raw_path or not raw_path.strip():
        raise SecurityValidationError("local_path must not be empty.")

    candidate = Path(raw_path.strip()).expanduser()
    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        raise SecurityValidationError(f"Configured local path does not exist: {raw_path}") from exc

    if not resolved.is_dir():
        raise SecurityValidationError(f"Configured local path is not a directory: {raw_path}")

    if not any(resolved.is_relative_to(root) for root in allowed_roots):
        raise SecurityValidationError(
            f"Access denied: '{raw_path}' is outside OCTOPUS_ALLOWED_LOCAL_ROOTS."
        )

    return resolved


def extract_zip_safely(
    zip_bytes: bytes,
    *,
    max_total_bytes: int = 50 * 1024 * 1024,
    max_files: int = 2000,
) -> dict[str, bytes]:
    """Safely extract allowed dbt files from a ZIP archive in memory.

    Prevents Zip-Slip path traversal, ZIP bombs (uncompressed byte cap), and
    rejects non-whitelisted executable/binary files.
    """
    if len(zip_bytes) > max_total_bytes:
        raise SecurityValidationError(
            f"ZIP archive exceeds upload limit ({max_total_bytes} bytes)."
        )

    extracted: dict[str, bytes] = {}
    total_uncompressed = 0

    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile as exc:
        raise SecurityValidationError("Uploaded file is not a valid ZIP archive.") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise SecurityValidationError(
                f"ZIP contains too many entries ({len(infos)} > {max_files})."
            )

        for info in infos:
            if info.is_dir():
                continue

            # Ignore macOS metadata artifacts silently
            if "__MACOSX/" in info.filename or Path(info.filename).name.startswith("._"):
                continue

            # Always validate path traversal BEFORE extension filtering
            rel_path = sanitize_relative_path(info.filename)
            ext = Path(rel_path).suffix.lower()
            if ext not in ALLOWED_EXTENSIONS:
                continue

            total_uncompressed += info.file_size
            if total_uncompressed > max_total_bytes:
                raise SecurityValidationError(
                    f"ZIP uncompressed payload exceeds safety limit ({max_total_bytes} bytes)."
                )

            data = zf.read(info)
            if len(data) != info.file_size:
                total_uncompressed += max(0, len(data) - info.file_size)
                if total_uncompressed > max_total_bytes:
                    raise SecurityValidationError("ZIP uncompressed payload exceeds safety limit.")

            extracted[rel_path] = data

    return extracted
