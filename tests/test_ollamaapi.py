"""Tests for ollamaapi.py: the exact-first tag matching over /api/ps rows.

The load-bearing case is the deleted base-name-equality clause: with several
same-family models installed (qwen3.5:9b-nvfp4 next to qwen3.5:4b-nvfp4),
base-name matching attributed one model's memory reading to another. Exact
spelling must win outright; the prefix fallback only fires when no exact
spelling is resident.
"""

from ollamaapi import size_vram_for_tag, tag_matches

GB = 1024 * 1024 * 1024


# ---------------------------------------------------------------------------
# tag_matches
# ---------------------------------------------------------------------------


def test_exact_spelling_matches_in_both_modes():
    assert tag_matches("qwen3:8b", "qwen3:8b", exact=True)
    assert tag_matches("qwen3:8b", "qwen3:8b")


def test_bare_tag_matches_its_latest_spelling_exactly():
    # Ollama lists a bare tag as "name:latest" - that's the same model.
    assert tag_matches("toy-model:latest", "toy-model", exact=True)


def test_prefix_matches_only_without_exact():
    # ps carries a more-qualified spelling than the registry tag.
    assert tag_matches("qwen3:8b-q4_K_M", "qwen3:8b")
    assert not tag_matches("qwen3:8b-q4_K_M", "qwen3:8b", exact=True)
    # ... and the other way around.
    assert tag_matches("qwen3:8b", "qwen3:8b-q4_K_M")
    assert not tag_matches("qwen3:8b", "qwen3:8b-q4_K_M", exact=True)


def test_base_name_equality_alone_no_longer_matches():
    # The deleted clause: same family, different size/quant is a DIFFERENT
    # model and must never match, fuzzily or otherwise.
    assert not tag_matches("qwen3.5:4b-nvfp4", "qwen3.5:9b-nvfp4")
    assert not tag_matches("qwen3.5:4b-nvfp4", "qwen3.5:9b-nvfp4", exact=True)


# ---------------------------------------------------------------------------
# size_vram_for_tag
# ---------------------------------------------------------------------------


def test_exact_match_beats_prefix_match():
    payload = {
        "models": [
            {"name": "qwen3:8b-q4_K_M", "size_vram": 3 * GB},  # prefix match
            {"name": "qwen3:8b", "size_vram": 5 * GB},  # exact match
        ]
    }
    assert size_vram_for_tag(payload, "qwen3:8b") == 5 * GB


def test_same_family_resident_next_to_exact_model_picks_exact():
    # The verified-reachable false positive: a same-family resident listed
    # first must not shadow the exact model's reading.
    payload = {
        "models": [
            {"name": "qwen3.5:4b-nvfp4", "size_vram": 4 * GB},
            {"name": "qwen3.5:9b-nvfp4", "size_vram": 9 * GB},
        ]
    }
    assert size_vram_for_tag(payload, "qwen3.5:9b-nvfp4") == 9 * GB


def test_base_name_only_resident_returns_none():
    # Only a same-family, differently-sized model is resident: no reading.
    payload = {"models": [{"name": "qwen3.5:4b-nvfp4", "size_vram": 4 * GB}]}
    assert size_vram_for_tag(payload, "qwen3.5:9b-nvfp4") is None


def test_prefix_fallback_still_finds_qualified_spelling():
    # No exact spelling resident -> the prefix fallback keeps working.
    payload = {"models": [{"name": "qwen3:8b-q4_K_M", "size_vram": 3 * GB}]}
    assert size_vram_for_tag(payload, "qwen3:8b") == 3 * GB


def test_model_key_spelling_and_non_numeric_size_tolerated():
    payload = {
        "models": [
            "not-a-dict",
            {"model": "qwen3:8b", "size_vram": "not-a-number"},
            {"model": "qwen3:8b", "size_vram": 2 * GB},
        ]
    }
    assert size_vram_for_tag(payload, "qwen3:8b") == 2 * GB


def test_empty_payload_returns_none():
    assert size_vram_for_tag({}, "qwen3:8b") is None
    assert size_vram_for_tag({"models": []}, "qwen3:8b") is None
