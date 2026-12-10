from pathlib import Path

import yaml

from app.core.security import (
    ALLOWED_EXTENSIONS,
    SecurityValidationError,
    safe_load_yaml,
    validate_local_directory,
)

_IGNORED_DIRS = {
    ".git",
    ".github",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dbt_packages",
    "dbt_modules",
    "logs",
    ".pytest_cache",
}
_ARTIFACT_NAMES = {"manifest.json", "catalog.json", "run_results.json"}


def _read_git_head_commit(project_dir: Path) -> str | None:
    """Read-only inspection of .git/HEAD without invoking external git binaries."""
    git_dir = project_dir / ".git"
    if not git_dir.is_dir():
        return None
    head_file = git_dir / "HEAD"
    try:
        if not head_file.resolve(strict=True).is_relative_to(project_dir):
            return None
        head_text = head_file.read_text(encoding="utf-8").strip()
    except OSError:
        return None

    if not head_text:
        return None
    if head_text.startswith("ref:"):
        ref_rel = head_text.split(":", 1)[1].strip()
        ref_path = git_dir / ref_rel
        try:
            if ref_path.is_file() and ref_path.resolve(strict=True).is_relative_to(project_dir):
                return ref_path.read_text(encoding="utf-8").strip()[:40]
        except OSError:
            pass
        packed = git_dir / "packed-refs"
        try:
            if packed.is_file() and packed.resolve(strict=True).is_relative_to(project_dir):
                for line in packed.read_text(encoding="utf-8").splitlines():
                    if line.startswith("#") or " " not in line:
                        continue
                    sha, ref_name = line.split(" ", 1)
                    if ref_name.strip() == ref_rel:
                        return sha.strip()[:40]
        except OSError:
            pass
        return None
    return head_text[:40]


def _read_project_paths(project_dir: Path, max_yaml_bytes: int) -> tuple[list[str], str]:
    """Read model-paths and target-path from dbt_project.yml if present."""
    for name in ("dbt_project.yml", "dbt_project.yaml"):
        candidate = project_dir / name
        if candidate.is_file():
            try:
                resolved = candidate.resolve(strict=True)
                if not resolved.is_relative_to(project_dir):
                    continue
                doc = safe_load_yaml(resolved.read_bytes(), max_bytes=max_yaml_bytes)
                if isinstance(doc, dict):
                    raw_models = doc.get("model-paths") or doc.get("source-paths") or ["models"]
                    model_paths = (
                        [str(p) for p in raw_models if isinstance(p, str)]
                        if isinstance(raw_models, list)
                        else ["models"]
                    )
                    target_path = str(doc.get("target-path") or "target")
                    return model_paths, target_path
            except (SecurityValidationError, yaml.YAMLError, OSError):
                break
    return ["models"], "target"


def scan_local_dbt_directory(
    raw_path: str,
    allowed_roots: list[Path],
    *,
    max_total_bytes: int = 50 * 1024 * 1024,
    max_files: int = 2000,
    max_yaml_bytes: int = 5 * 1024 * 1024,
) -> tuple[dict[str, bytes], str | None]:
    """Safely discover and read dbt metadata/model files from a local read-only directory.

    Enforces:
    - Directory must be inside OCTOPUS_ALLOWED_LOCAL_ROOTS
    - Any symlink resolving outside the validated project directory is blocked/rejected
    - Only whitelisted dbt file extensions and expected project paths are read
    """
    project_dir = validate_local_directory(raw_path, allowed_roots)
    model_paths, target_path = _read_project_paths(project_dir, max_yaml_bytes)

    collected: dict[str, bytes] = {}
    total_bytes = 0

    def _add_file(path: Path) -> None:
        nonlocal total_bytes
        if len(collected) >= max_files:
            raise SecurityValidationError(
                f"Local directory scan exceeded file limit ({max_files})."
            )
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            return
        if not resolved.is_relative_to(project_dir):
            raise SecurityValidationError(
                f"Symlink escape detected outside project root: {path.name}"
            )
        if not resolved.is_file():
            return
        ext = resolved.suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            return
        rel_key = path.relative_to(project_dir).as_posix()
        if rel_key in collected:
            return
        size = resolved.stat().st_size
        total_bytes += size
        if total_bytes > max_total_bytes:
            raise SecurityValidationError(
                f"Local directory payload exceeds safety limit ({max_total_bytes} bytes)."
            )
        collected[rel_key] = resolved.read_bytes()

    # 1. Root dbt_project.yml & any root-level artifacts (supports pointing directly at target/)
    for child in sorted(project_dir.iterdir()):
        if child.is_dir():
            continue
        lname = child.name.lower()
        if lname in ("dbt_project.yml", "dbt_project.yaml") or lname in _ARTIFACT_NAMES:
            _add_file(child)

    # 2. Target artifacts directory (target/manifest.json, catalog.json, run_results.json)
    target_dir = project_dir / target_path
    if target_dir.is_dir():
        for artifact_name in sorted(_ARTIFACT_NAMES):
            art_file = target_dir / artifact_name
            if art_file.exists():
                _add_file(art_file)

    # 3. Configured model-paths (models/**/*.yml|yaml|sql)
    for rel_model_dir in model_paths:
        sub_dir = project_dir / rel_model_dir
        if not sub_dir.is_dir():
            continue
        for path in sorted(sub_dir.rglob("*")):
            if any(part in _IGNORED_DIRS for part in path.relative_to(project_dir).parts):
                continue
            if path.is_file() or path.is_symlink():
                _add_file(path)

    # 4. Fallback: if user pointed directly at a flat folder containing schema.yml / .sql files
    if not collected:
        for child in sorted(project_dir.iterdir()):
            if child.name in _IGNORED_DIRS or child.is_dir():
                continue
            _add_file(child)

    if not collected:
        raise SecurityValidationError(
            "No dbt files (manifest.json, catalog.json, schema.yml, or models/*.sql) "
            f"found in '{raw_path}'."
        )

    commit_hash = _read_git_head_commit(project_dir)
    return collected, commit_hash
