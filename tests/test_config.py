"""Tests for config.py: models.toml parsing, pack discovery, CLI validation."""

import pytest

from cli import validate_choices
from config import HARNESSES, ConfigError, discover_packs, load_models


def test_load_models_happy_path(tmp_path):
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        """
["local-model"]
tag = "qwen3.6-35b-a3b"
backend = "local"
context_length = 32768
temperature = 0.7
thinking = "medium"

["cloud-model"]
tag = "gpt-oss:120b"
backend = "ollama-cloud"
host = "https://ollama.com"
"""
    )

    models = load_models(models_toml)

    assert set(models) == {"local-model", "cloud-model"}

    local = models["local-model"]
    assert local.tag == "qwen3.6-35b-a3b"
    assert local.backend == "local"
    assert local.context_length == 32768
    assert local.temperature == 0.7
    assert local.thinking == "medium"
    assert local.host is None

    cloud = models["cloud-model"]
    assert cloud.tag == "gpt-oss:120b"
    assert cloud.backend == "ollama-cloud"
    assert cloud.host == "https://ollama.com"
    # unset optional fields stay None, not e.g. 0 or ""
    assert cloud.context_length is None
    assert cloud.temperature is None
    assert cloud.thinking is None


def test_load_models_malformed_toml_names_the_path(tmp_path):
    models_toml = tmp_path / "models.toml"
    models_toml.write_text("this is not [valid toml")

    with pytest.raises(ConfigError) as exc_info:
        load_models(models_toml)

    assert str(models_toml) in str(exc_info.value)


def test_load_models_missing_required_field(tmp_path):
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        """
["broken-model"]
tag = "some-tag"
"""
    )

    with pytest.raises(ConfigError) as exc_info:
        load_models(models_toml)

    assert str(models_toml) in str(exc_info.value)
    assert "backend" in str(exc_info.value)


def test_validate_choices_unknown_model_lists_valid_choices():
    error = validate_choices(["nope"], ["local-model", "cloud-model"], "model")

    assert error is not None
    assert "nope" in error
    assert "local-model" in error
    assert "cloud-model" in error


def test_validate_choices_unknown_harness_lists_valid_choices():
    error = validate_choices(["nope"], list(HARNESSES), "harness")

    assert error is not None
    assert "nope" in error
    for harness_name in HARNESSES:
        assert harness_name in error


def test_validate_choices_all_known_returns_none():
    assert validate_choices(["pi", "goose"], list(HARNESSES), "harness") is None


def test_discover_packs_tolerates_missing_tasks_dir(tmp_path):
    assert discover_packs(tmp_path / "does-not-exist") == {}


def test_discover_packs_finds_pack_toml_files(tmp_path):
    tasks_dir = tmp_path / "tasks"
    pack_dir = tasks_dir / "coding_python"
    pack_dir.mkdir(parents=True)
    (pack_dir / "pack.toml").write_text('id = "coding-python"\nversion = "1"\n')

    packs = discover_packs(tasks_dir)

    assert set(packs) == {"coding-python"}
    assert packs["coding-python"].version == "1"
    assert packs["coding-python"].path == pack_dir
