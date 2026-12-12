"""Sampler subprocess environment selection in draw._sampler_env()."""
from isoworld import draw, host


def test_sampler_env_sets_expandable_segments_on_nvidia(monkeypatch):
    monkeypatch.delenv("PYTORCH_CUDA_ALLOC_CONF", raising=False)
    monkeypatch.setattr(host, "gpu", lambda: dict(kind="nvidia", name="RTX 4090", vram_mib=24576))
    env = draw._sampler_env()
    assert env["PYTORCH_CUDA_ALLOC_CONF"] == "expandable_segments:True"


def test_sampler_env_skips_expandable_segments_on_amd(monkeypatch):
    monkeypatch.delenv("PYTORCH_CUDA_ALLOC_CONF", raising=False)
    monkeypatch.setattr(host, "gpu", lambda: dict(kind="amd", name="AMD GPU", vram_mib=16304))
    env = draw._sampler_env()
    assert "PYTORCH_CUDA_ALLOC_CONF" not in env


def test_sampler_env_respects_caller_override(monkeypatch):
    monkeypatch.setenv("PYTORCH_CUDA_ALLOC_CONF", "max_split_size_mb:128")
    monkeypatch.setattr(host, "gpu", lambda: dict(kind="amd", name="AMD GPU", vram_mib=16304))
    env = draw._sampler_env()
    assert env["PYTORCH_CUDA_ALLOC_CONF"] == "max_split_size_mb:128"
