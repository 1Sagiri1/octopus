from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="OCTOPUS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Octopus BI Metadata & Governance Platform"
    database_url: str = "sqlite:///./octopus_dev.db"
    encryption_key: str = ""
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    allowed_local_roots: str = ""
    superset_base_url: str = "http://localhost:8088"
    superset_mcp_url: str = "http://localhost:5008/mcp"
    public_base_url: str = "http://localhost:8000"
    auth_enabled: bool = False
    super_admin_roles: str = "Admin"
    bi_admin_roles: str = "Admin,Alpha,BI_Admin"
    max_upload_bytes: int = 50 * 1024 * 1024  # 50 MiB
    max_zip_files: int = 2000
    max_single_yaml_bytes: int = 5 * 1024 * 1024  # 5 MiB

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def allowed_local_root_paths(self) -> list[Path]:
        roots: list[Path] = []
        for raw in self.allowed_local_roots.split(","):
            item = raw.strip()
            if item:
                roots.append(Path(item).expanduser().resolve())
        return roots


@lru_cache
def get_settings() -> Settings:
    return Settings()
