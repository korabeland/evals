"""Load the model registry (models.toml) and discover task-packs.

Also holds the static harness registry (name -> adapter module path). The
adapter modules themselves arrive in later units; this file just names them
so the CLI can validate --harness values before anything is implemented.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path


class ConfigError(Exception):
    """Raised when config on disk (models.toml, pack.toml, ...) can't be used.

    Always names the offending file path, so a CLI user sees "models.toml is
    broken" instead of a raw tomllib traceback.
    """


@dataclass
class ModelEntry:
    name: str
    tag: str
    backend: str
    host: str | None = None
    context_length: int | None = None
    temperature: float | None = None
    thinking: str | None = None
    # Metered-backend price table (USD per million tokens). Only meaningful
    # when backend == "metered"; cost_usd stays blank without both prices.
    # Subscription-flat backends (local, ollama-cloud) never set these.
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None

    @property
    def backend_type(self) -> str:
        """The results-log local/cloud dichotomy: anything not served on this
        machine (ollama-cloud, metered, ...) is "cloud"."""
        return "local" if self.backend == "local" else "cloud"


@dataclass
class PackInfo:
    id: str
    version: str
    path: Path


# Harness name -> import path. Modules land in later units (U5, U7); this
# registry exists now so the CLI can validate --harness values up front.
HARNESSES: dict[str, str] = {
    "pi": "harnesses.pi",
    "qwen-code": "harnesses.qwen_code",
    "goose": "harnesses.goose",
}


def load_models(path: str | Path) -> dict[str, ModelEntry]:
    """Parse models.toml into a dict of name -> ModelEntry.

    Each top-level table is one model, keyed by its registry name (the value
    --model takes on the CLI). Malformed TOML is re-raised as ConfigError
    naming the file, never a raw tomllib traceback.
    """
    path = Path(path)
    try:
        with path.open("rb") as f:
            raw = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: malformed TOML ({e})") from e
    except FileNotFoundError as e:
        raise ConfigError(f"{path}: model registry file not found") from e

    models: dict[str, ModelEntry] = {}
    for name, fields in raw.items():
        if not isinstance(fields, dict):
            raise ConfigError(
                f"{path}: entry {name!r} must be a table, got {type(fields).__name__}"
            )
        try:
            tag = fields["tag"]
            backend = fields["backend"]
        except KeyError as e:
            raise ConfigError(
                f"{path}: entry {name!r} is missing required field {e.args[0]!r}"
            ) from e
        models[name] = ModelEntry(
            name=name,
            tag=tag,
            backend=backend,
            host=fields.get("host"),
            context_length=fields.get("context_length"),
            temperature=fields.get("temperature"),
            thinking=fields.get("thinking"),
            input_price_per_mtok=fields.get("input_price_per_mtok"),
            output_price_per_mtok=fields.get("output_price_per_mtok"),
        )
    return models


def discover_packs(tasks_dir: str | Path) -> dict[str, PackInfo]:
    """Scan tasks/*/pack.toml for task-packs, keyed by pack id.

    Tolerates tasks_dir not existing yet (returns {}) since task-packs land
    in a later unit (U3).
    """
    tasks_dir = Path(tasks_dir)
    packs: dict[str, PackInfo] = {}
    if not tasks_dir.is_dir():
        return packs

    for pack_toml in sorted(tasks_dir.glob("*/pack.toml")):
        try:
            with pack_toml.open("rb") as f:
                raw = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"{pack_toml}: malformed TOML ({e})") from e
        try:
            pack_id = raw["id"]
            version = raw["version"]
        except KeyError as e:
            raise ConfigError(
                f"{pack_toml}: missing required field {e.args[0]!r}"
            ) from e
        packs[pack_id] = PackInfo(id=pack_id, version=version, path=pack_toml.parent)
    return packs
