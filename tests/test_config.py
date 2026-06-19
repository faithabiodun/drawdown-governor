"""Config validation must fail fast and catch the dangerous mistakes."""
import copy

import pytest
import yaml

from agent.config import validate, load_config, ConfigError


def _base():
    with open("config.yaml") as f:
        return yaml.safe_load(f)


def test_repo_config_passes_in_dry_run_mode():
    # The shipped config has a placeholder universe, so it's only valid for live=False.
    assert validate(_base(), live=False) == []


def test_soft_cap_must_be_below_hard_cap():
    cfg = _base()
    cfg["risk"]["d_soft"] = 0.30
    cfg["risk"]["d_hard"] = 0.30
    errs = validate(cfg, live=False)
    assert any("strictly below" in e for e in errs)


def test_bad_registry_address_rejected():
    cfg = _base()
    cfg["contest"]["registry_contract"] = "not-an-address"
    assert any("registry_contract" in e for e in validate(cfg, live=False))


def test_live_requires_149_tokens():
    cfg = _base()
    errs = validate(cfg, live=True)
    assert any("149" in e for e in errs)


def test_stable_must_be_in_universe():
    cfg = _base()
    cfg["execution"]["stable"] = "ZZZ"
    assert any("stable" in e for e in validate(cfg, live=False))


def test_duplicate_universe_rejected():
    cfg = _base()
    cfg["universe"] = cfg["universe"] + [cfg["universe"][1]]
    assert any("duplicate" in e for e in validate(cfg, live=False))


def test_load_config_raises_on_invalid(tmp_path):
    cfg = _base()
    cfg["risk"]["d_soft"] = 0.9
    cfg["risk"]["d_hard"] = 0.3
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(cfg))
    with pytest.raises(ConfigError):
        load_config(str(p), live=False)
