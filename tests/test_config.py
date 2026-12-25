"""Tests for config.py: models.toml parsing, pack discovery, CLI validation."""

import pytest

import runner
import settings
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
max_tokens = 1024
temperature = 0.7
thinking = "medium"

["cloud-model"]
tag = "gpt-oss:120b"
backend = "ollama-cloud"
upstream = "https://ollama.com"
"""
    )

    models = load_models(models_toml)

    assert set(models) == {"local-model", "cloud-model"}

    local = models["local-model"]
    assert local.tag == "qwen3.6-35b-a3b"
    assert local.backend == "local"
    assert local.context_length == 32768
    assert local.max_tokens == 1024
    assert local.temperature == 0.7
    assert local.thinking == "medium"
    assert local.upstream is None

    cloud = models["cloud-model"]
    assert cloud.tag == "gpt-oss:120b"
    assert cloud.backend == "ollama-cloud"
    assert cloud.upstream == "https://ollama.com"
    # unset optional fields stay None, not e.g. 0 or ""
    assert cloud.context_length is None
    assert cloud.temperature is None
    assert cloud.thinking is None


def test_laguna_guide_entry_matches_the_published_runs(tmp_path):
    """Following docs/laguna-xs2-64k.md must repeat the published Laguna rows' settings."""
    guide = (runner.REPO_ROOT / "docs" / "laguna-xs2-64k.md").read_text()
    settings_toml = tmp_path / "settings.toml"
    settings_toml.write_text(guide.split("```toml\n", 1)[1].split("```", 1)[0])

    laguna = settings.load_settings(settings_toml).models["laguna-xs.2"]

    assert laguna.tag == "laguna-xs.2:nvfp4-64k"
    assert laguna.backend == "local"
    assert laguna.context_length == 64000
    assert laguna.max_tokens == 49152
    assert laguna.thinking == "on"


def test_load_models_rejects_host_alias(tmp_path):
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        '[cloud]\ntag="m"\nbackend="ollama-cloud"\nhost="https://ollama.com"\n'
    )

    with pytest.raises(ConfigError, match="host is unsupported; use upstream"):
        load_models(models_toml)


@pytest.mark.parametrize("value", [0, -1, 1.5, True])
def test_load_models_rejects_invalid_max_tokens(tmp_path, value):
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        f'[local]\ntag="m"\nbackend="local"\nmax_tokens={str(value).lower()}\n'
    )
    with pytest.raises(ConfigError, match="max_tokens must be a positive integer"):
        load_models(models_toml)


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


def _toy_registry(tmp_path):
    """A two-model registry for exercising runner.run's preflight validation
    (the single validation home — cli.py's run subcommand just delegates)."""
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        '["local-model"]\ntag = "m"\nbackend = "local"\n\n'
        '["cloud-model"]\ntag = "c"\nbackend = "ollama-cloud"\n'
    )
    return models_toml


def test_run_unknown_model_exits_1_and_lists_valid_choices(tmp_path, capsys):
    rc = runner.run(
        models=["nope"],
        harnesses=["pi"],
        pack="whatever",
        models_toml=_toy_registry(tmp_path),
        tasks_dir=tmp_path / "tasks",
        results_path=tmp_path / "results.csv",
    )

    assert rc == 1
    err = capsys.readouterr().err
    assert "nope" in err
    assert "local-model" in err
    assert "cloud-model" in err


def test_run_unknown_harness_exits_1_and_lists_valid_choices(tmp_path, capsys):
    rc = runner.run(
        models=["local-model"],
        harnesses=["nope"],
        pack="whatever",
        models_toml=_toy_registry(tmp_path),
        tasks_dir=tmp_path / "tasks",
        results_path=tmp_path / "results.csv",
    )

    assert rc == 1
    err = capsys.readouterr().err
    assert "nope" in err
    for harness_name in HARNESSES:
        assert harness_name in err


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
