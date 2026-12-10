import base64
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.core.security import (
    SecurityValidationError,
    decrypt_secret,
    encrypt_secret,
    redact_secrets,
    sanitize_relative_path,
)
from app.dbt_connector.local_scanner import scan_local_dbt_directory

_ALLOWED_GIT_SCHEMES = {"https", "http", "file"}


def validate_git_repo_url(repo_url: str) -> str:
    cleaned = (repo_url or "").strip()
    if not cleaned:
        raise SecurityValidationError("Git repo_url must not be empty.")
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in _ALLOWED_GIT_SCHEMES:
        raise SecurityValidationError(
            f"Unsupported Git URL scheme '{parsed.scheme}'. Allowed: https, http, file."
        )
    if parsed.username or parsed.password:
        raise SecurityValidationError(
            "Do not embed credentials inside repo_url; supply read-only token separately."
        )
    return cleaned


def encrypt_git_config(
    *,
    repo_url: str,
    branch: str,
    subdir: str | None,
    token: str | None,
    encryption_key: str,
) -> str:
    safe_url = validate_git_repo_url(repo_url)
    safe_subdir = sanitize_relative_path(subdir) if subdir and subdir.strip() else ""
    payload = {
        "repo_url": safe_url,
        "branch": (branch or "main").strip(),
        "subdir": safe_subdir,
        "token": (token or "").strip(),
    }
    return encrypt_secret(json.dumps(payload), encryption_key)


def decrypt_git_config(ciphertext: str, encryption_key: str) -> dict[str, Any]:
    raw = decrypt_secret(ciphertext, encryption_key)
    data = json.loads(raw)
    return {
        "repo_url": str(data.get("repo_url") or ""),
        "branch": str(data.get("branch") or "main"),
        "subdir": str(data.get("subdir") or ""),
        "token": str(data.get("token") or ""),
    }


def clone_and_scan_git_dbt_repo(
    *,
    repo_url: str,
    branch: str = "main",
    subdir: str = "",
    token: str = "",
    max_total_bytes: int = 50 * 1024 * 1024,
    max_files: int = 2000,
    max_yaml_bytes: int = 5 * 1024 * 1024,
    timeout_seconds: int = 90,
) -> tuple[dict[str, bytes], str | None]:
    """Read-only shallow clone of a dbt Git repository into a temporary directory.

    Never pushes or mutates the repository; passes optional read-only PAT via
    ephemeral HTTP Authorization header so credentials never touch disk or logs.
    """
    safe_url = validate_git_repo_url(repo_url)
    safe_branch = (branch or "main").strip()
    if safe_branch.startswith("-"):
        raise SecurityValidationError("Invalid Git branch name.")
    safe_subdir = sanitize_relative_path(subdir) if subdir and subdir.strip() else ""

    with tempfile.TemporaryDirectory(prefix="octopus_dbt_git_") as tmp:
        clone_dir = Path(tmp) / "repo"
        cmd = ["git"]
        if token and safe_url.startswith(("https://", "http://")):
            basic = base64.b64encode(f"oauth2:{token}".encode()).decode("ascii")
            cmd.extend(["-c", f"http.extraheader=Authorization: Basic {basic}"])
        cmd.extend(
            [
                "clone",
                "--depth",
                "1",
                "--single-branch",
                "--branch",
                safe_branch,
                "--",
                safe_url,
                str(clone_dir),
            ]
        )

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SecurityValidationError(f"Git clone failed: {redact_secrets(str(exc))}") from exc

        if proc.returncode != 0:
            err_msg = redact_secrets((proc.stderr or proc.stdout or "unknown error").strip()[:400])
            raise SecurityValidationError(f"Git clone exited with {proc.returncode}: {err_msg}")

        rev_proc = subprocess.run(
            ["git", "-C", str(clone_dir), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        commit_hash = rev_proc.stdout.strip()[:40] if rev_proc.returncode == 0 else None

        target_dir = (clone_dir / safe_subdir) if safe_subdir else clone_dir
        files, _ = scan_local_dbt_directory(
            str(target_dir),
            [clone_dir.resolve()],
            max_total_bytes=max_total_bytes,
            max_files=max_files,
            max_yaml_bytes=max_yaml_bytes,
        )
        return files, commit_hash
