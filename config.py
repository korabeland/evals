"""Load the model registry (models.toml) and discover task-packs.

Also holds the static harness registry (name -> adapter module path) —
the single place a new harness gets registered; the adapter modules live
in harnesses/.
"""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass, field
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
    context_length: int | None = None
    temperature: float | None = None
    thinking: str | None = None
    sampling: dict = field(default_factory=dict)
    upstream: str | None = None
    api_key_env: str | None = None
    free_tier: bool = False
    # Metered-backend price table (USD per million tokens). Only meaningful
    # when backend == "metered"; cost_usd stays blank without both prices.
    # Local/free runs do not use a price table; paid routes are disabled.
    input_price_per_mtok: float | None = None
    output_price_per_mtok: float | None = None
    max_tokens: int | None = None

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
    # G1: grade the files already on disk when the agent hits its time limit.
    # Off unless pack.toml sets grade_late_timeouts = true (only v5 does).
    grade_late_timeouts: bool = False


# Harness name -> import path. Adding a harness = one entry here plus its
# adapter module in harnesses/ (see harnesses/__init__.py for the contract).
HARNESSES: dict[str, str] = {
    "pi": "harnesses.pi",
    "opencode": "harnesses.opencode",
    "mini-swe-agent": "harnesses.mini_swe_agent",
    "qwen-code": "harnesses.qwen_code",
    "goose": "harnesses.goose",
    "claude-code": "harnesses.claude_code",
}


def parse_models_table(raw: dict, path: Path) -> dict[str, ModelEntry]:
    """Validate a mapping of model names to TOML tables into ModelEntry objects."""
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
        if (
            not isinstance(tag, str)
            or not tag
            or backend not in {"local", "ollama-cloud", "openrouter", "nvidia", "metered"}
        ):
            raise ConfigError(f"{path}: entry {name!r} has invalid tag or backend")
        if type(fields.get("free_tier", False)) is not bool:
            raise ConfigError(f"{path}: entry {name!r}: free_tier must be a boolean")
        context = fields.get("context_length")
        if context is not None and (type(context) is not int or context <= 0):
            raise ConfigError(
                f"{path}: entry {name!r}: context_length must be a positive integer"
            )
        max_tokens = fields.get("max_tokens")
        if max_tokens is not None and (type(max_tokens) is not int or max_tokens <= 0):
            raise ConfigError(
                f"{path}: entry {name!r}: max_tokens must be a positive integer"
            )
        temperature = fields.get("temperature")
        if temperature is not None and (
            type(temperature) not in (int, float)
            or not math.isfinite(temperature)
            or not 0 <= temperature <= 2
        ):
            raise ConfigError(
                f"{path}: entry {name!r}: temperature must be finite and between 0 and 2"
            )
        sampling = fields.get("sampling", {})
        if not isinstance(sampling, dict) or any(
            key not in {"top_k", "top_p", "min_p", "presence_penalty", "repeat_penalty"}
            or type(value) not in (int, float)
            or not math.isfinite(value)
            for key, value in sampling.items()
        ):
            raise ConfigError(f"{path}: entry {name!r}: invalid sampling parameters")
        if fields.get("thinking") is not None and not isinstance(
            fields["thinking"], str
        ):
            raise ConfigError(f"{path}: entry {name!r}: thinking must be a string")
        if "host" in fields:
            raise ConfigError(
                f"{path}: entry {name!r}: host is unsupported; use upstream"
            )
        for field_name in ("upstream", "api_key_env"):
            if fields.get(field_name) is not None and (
                not isinstance(fields[field_name], str) or not fields[field_name]
            ):
                raise ConfigError(
                    f"{path}: entry {name!r}: {field_name} must be a nonempty string"
                )
        models[name] = ModelEntry(
            name=name,
            tag=tag,
            backend=backend,
            context_length=fields.get("context_length"),
            max_tokens=max_tokens,
            temperature=fields.get("temperature"),
            thinking=fields.get("thinking"),
            sampling=sampling,
            upstream=fields.get("upstream"),
            api_key_env=fields.get("api_key_env"),
            free_tier=fields.get("free_tier", False),
            input_price_per_mtok=fields.get("input_price_per_mtok"),
            output_price_per_mtok=fields.get("output_price_per_mtok"),
        )
    return models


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

    return parse_models_table(raw, path)


def load_effective_models(
    path: str | Path,
    extra_models: dict[str, ModelEntry] | None = None,
) -> dict[str, ModelEntry]:
    """Load base models.toml and merge optional settings.toml model overrides."""
    models = load_models(path)
    if extra_models:
        models.update(extra_models)
    return models


def validate_execution(entry: ModelEntry) -> None:
    if entry.backend == "metered":
        raise ConfigError(f"model {entry.name!r}: paid metered routes are disabled")
    if entry.backend != "local" and not entry.free_tier:
        raise ConfigError(
            f"model {entry.name!r}: cloud runs require free_tier=true; no paid routes enabled"
        )
    if entry.backend == "openrouter" and not entry.tag.endswith(":free"):
        raise ConfigError(f"model {entry.name!r}: OpenRouter model must end in :free")


def discover_packs(tasks_dir: str | Path) -> dict[str, PackInfo]:
    """Scan tasks/*/pack.toml for task-packs, keyed by pack id.

    Tolerates tasks_dir not existing (returns {}) so cloud-only or
    bench-only setups don't need a tasks/ tree.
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
        packs[pack_id] = PackInfo(
            id=pack_id,
            version=version,
            path=pack_toml.parent,
            grade_late_timeouts=bool(raw.get("grade_late_timeouts", False)),
        )
    return packs
