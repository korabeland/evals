"""Optional user settings loaded from ~/.config/evals/settings.toml.

This file lets a user add models, point results to a custom CSV, and override
program paths without editing the repository. A missing file is normal and
returns empty defaults. Tests override DEFAULT_PATH via tests/conftest.py so
personal settings never affect test runs.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from config import ConfigError, ModelEntry, parse_models_table

DEFAULT_PATH = Path.home() / ".config" / "evals" / "settings.toml"
REPO_ROOT = Path(__file__).resolve().parent


@dataclass
class Settings:
    models: dict[str, ModelEntry] = field(default_factory=dict)
    results_file: Path | None = None
    programs: dict[str, str] = field(default_factory=dict)


def load_settings(path: str | Path | None = None) -> Settings:
    """Read settings.toml if it exists; return empty defaults if missing."""
    settings_path = Path(path) if path is not None else DEFAULT_PATH
    if not settings_path.exists():
        return Settings()

    try:
        with settings_path.open("rb") as f:
            raw = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{settings_path}: malformed TOML ({e})") from e
    except OSError as e:
        raise ConfigError(f"{settings_path}: could not read settings ({e})") from e

    if not isinstance(raw, dict):
        raise ConfigError(f"{settings_path}: settings file must be a TOML table")

    results_file: Path | None = None
    if "results_file" in raw:
        rf = raw["results_file"]
        if not isinstance(rf, str) or not rf.strip():
            raise ConfigError(
                f"{settings_path}: results_file must be a nonempty string"
            )
        p = Path(rf).expanduser()
        results_file = p if p.is_absolute() else REPO_ROOT / p

    programs: dict[str, str] = {}
    if "programs" in raw:
        raw_programs = raw["programs"]
        if not isinstance(raw_programs, dict):
            raise ConfigError(f"{settings_path}: [programs] must be a table")
        for key, value in raw_programs.items():
            if not isinstance(value, str) or not value.strip():
                raise ConfigError(
                    f"{settings_path}: programs.{key!r} must be a nonempty string"
                )
            programs[key] = str(Path(value).expanduser())

    models: dict[str, ModelEntry] = {}
    if "models" in raw:
        raw_models = raw["models"]
        if not isinstance(raw_models, dict):
            raise ConfigError(f"{settings_path}: [models] must be a table")
        models = parse_models_table(raw_models, settings_path)

    return Settings(models=models, results_file=results_file, programs=programs)


def resolve_results_path(default: Path) -> Path:
    """Return results_file from settings.toml if set, otherwise default."""
    loaded = load_settings()
    return loaded.results_file if loaded.results_file is not None else default
