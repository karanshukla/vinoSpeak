import numpy as np
import pytest

from vino_speak import model, ovfetch


@pytest.fixture(autouse=True)
def no_real_preload(monkeypatch):
    """A developer's ~/.local/lib/ovfetch-npu must not be dlopen()ed by a
    test; the preload tests reset this to None themselves."""
    monkeypatch.setattr(ovfetch, "_preloaded", [])


@pytest.fixture(autouse=True)
def p_cores_reachable(monkeypatch):
    """Whether intel_lpmd has parked this machine's P-cores must not change a test."""
    monkeypatch.setattr(model, "efficiency_cores_only", lambda p_cores=None: False)


@pytest.fixture(autouse=True)
def no_real_data_home(monkeypatch, tmp_path_factory):
    """A developer's ~/.local/share (where vinoWhisper may keep the translation
    model) must not be read by a test."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path_factory.mktemp("data")))
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


class FakeTensor:
    def __init__(self, *args):
        if len(args) == 1:
            self.data = args[0]
        else:
            self.element_type, self.shape = args
            self.data = np.zeros(self.shape, dtype=np.float32)


class FakeOpenVINO:
    Tensor = FakeTensor


class FakeSoundFile:
    """soundfile.SoundFile for writing: keeps what was written and leaves
    the format's name in the file when it closes."""

    opened: list["FakeSoundFile"] = []

    def __init__(self, path, mode, samplerate, channels, subtype, format):
        assert mode == "w" and channels == 1
        self.path, self.rate, self.subtype, self.format = path, samplerate, subtype, format
        self.writes = []
        FakeSoundFile.opened.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        from pathlib import Path

        saved = f"{self.format}/{self.subtype}".encode()
        if hasattr(self.path, "write"):
            self.path.write(saved)
        else:
            Path(self.path).write_bytes(saved)

    def write(self, samples):
        self.writes.append(np.array(samples))
