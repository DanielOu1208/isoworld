"""Multi-GPU selection (CUDA_VISIBLE_DEVICES) in host.gpu() and default GPU lock path."""
from types import SimpleNamespace
from isoworld import host


def _fake_nvidia(monkeypatch, rows):
    seen = []
    monkeypatch.setattr(host.shutil, "which", lambda n: "/usr/bin/nvidia-smi" if n == "nvidia-smi" else None)
    monkeypatch.setattr(host, "MAC", False)
    monkeypatch.setattr(host.glob, "glob", lambda _: [])

    def fake_run(cmd, **_):
        seen.append(cmd)
        if "-i" in cmd:
            target = cmd[cmd.index("-i") + 1]
            if target not in rows:
                return SimpleNamespace(returncode=2, stdout="", stderr="No devices were found")
            return SimpleNamespace(returncode=0, stdout=rows[target] + "\n")
        return SimpleNamespace(returncode=0, stdout="\n".join(rows.values()) + "\n")

    monkeypatch.setattr(host.subprocess, "run", fake_run)
    return seen


ROWS = {
    "0": "0, NVIDIA GeForce RTX 3090, 24576, 18000, 72",
    "3": "3, NVIDIA GeForce RTX 3090, 24576, 1, 39",
    "GPU-3333": "3, NVIDIA GeForce RTX 3090, 24576, 1, 39",
}


def test_gpu_default_uses_first_card(monkeypatch):
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    seen = _fake_nvidia(monkeypatch, ROWS)
    g = host.gpu()
    assert g == dict(kind="nvidia", index=0, name="NVIDIA GeForce RTX 3090", vram_mib=24576, used_mib=18000, temp_c=72)
    assert "-i" not in seen[0]


def test_gpu_respects_cuda_visible_devices_index_and_list(monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "3, 0")
    seen = _fake_nvidia(monkeypatch, ROWS)
    g = host.gpu()
    assert g == dict(kind="nvidia", index=3, name="NVIDIA GeForce RTX 3090", vram_mib=24576, used_mib=1, temp_c=39)
    assert seen[0][:3] == ["nvidia-smi", "-i", "3"]


def test_gpu_respects_cuda_visible_devices_uuid(monkeypatch):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "GPU-3333")
    seen = _fake_nvidia(monkeypatch, ROWS)
    g = host.gpu()
    assert g["index"] == 3 and g["used_mib"] == 1
    assert seen[0][:3] == ["nvidia-smi", "-i", "GPU-3333"]


def test_gpu_hidden_or_invalid_cuda_visible_devices(monkeypatch):
    for val in ("", "  ", "-1", "NoDevFiles", ",3"):
        monkeypatch.setenv("CUDA_VISIBLE_DEVICES", val)
        seen = _fake_nvidia(monkeypatch, ROWS)
        assert host.gpu() is None
        assert seen == []

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "99")
    _fake_nvidia(monkeypatch, ROWS)
    assert host.gpu() is None


def test_gpu_lock_path_per_card_and_override(monkeypatch, tmp_path):
    monkeypatch.setenv("ISOWORLD_HOME", str(tmp_path))
    monkeypatch.delenv("ISOWORLD_GPU_LOCK", raising=False)
    _fake_nvidia(monkeypatch, ROWS)

    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    assert host._gpu_lock_path() == tmp_path / "gpu.lock"

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    assert host._gpu_lock_path() == tmp_path / "gpu.lock"

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "3")
    assert host._gpu_lock_path() == tmp_path / "gpu-3.lock"

    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "GPU-3333")
    assert host._gpu_lock_path() == tmp_path / "gpu-3.lock"

    monkeypatch.setenv("ISOWORLD_GPU_LOCK", str(tmp_path / "custom.lock"))
    assert host._gpu_lock_path() == tmp_path / "custom.lock"


def test_gpu_wsl_decimals_and_not_available(monkeypatch):
    """WSL 2's nvidia-smi prints the temperature with decimals; some drivers print [N/A] (issue #9)."""
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    _fake_nvidia(monkeypatch, {"0": "0, NVIDIA GeForce RTX 4080, 16376, 1200, 32.20"})
    assert host.gpu() == dict(kind="nvidia", index=0, name="NVIDIA GeForce RTX 4080", vram_mib=16376, used_mib=1200, temp_c=32)
    _fake_nvidia(monkeypatch, {"0": "0, NVIDIA GeForce RTX 4080, 16376, [N/A], [N/A]"})
    g = host.gpu()
    assert g["used_mib"] is None and g["temp_c"] is None
