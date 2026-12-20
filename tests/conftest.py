"""Keep local model settings and Qoder credentials out of offline tests."""

import pytest


@pytest.fixture(autouse=True)
def isolated_model_settings(tmp_path_factory, monkeypatch):
    monkeypatch.setenv(
        "ALGO_RSI_CONFIG",
        str(tmp_path_factory.getbasetemp() / "unused-host-config.toml"),
    )
    monkeypatch.delenv("QODER_PERSONAL_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("QODER_SERVICE_ACCOUNT_KEY", raising=False)
    monkeypatch.setenv(
        "QODER_CONFIG_DIR", str(tmp_path_factory.getbasetemp() / "mock-cli-config")
    )
