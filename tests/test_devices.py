from __future__ import annotations

import subprocess
import sys
from types import ModuleType, SimpleNamespace

import pytest

from vino_speak import devices, ovfetch, translate, tts


@pytest.fixture(autouse=True)
def _clear_device_cache():
    # Held here: a test's monkeypatch may still be in place at teardown.
    available = devices.available
    available.cache_clear()
    yield
    available.cache_clear()


def test_importing_vino_speak_and_devices_does_not_import_openvino_or_numpy():
    code = (
        "import sys, vino_speak, vino_speak.devices; "
        "assert 'openvino' not in sys.modules; "
        "assert 'numpy' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_candidates_auto_orders_available_devices_npu_gpu_cpu():
    assert devices.candidates("auto", available_devices=["CPU", "GPU.0", "NPU"]) == [
        "NPU",
        "GPU",
        "CPU",
    ]
    assert devices.candidates("AUTO", available_devices=["CPU", "GPU.0"]) == ["GPU", "CPU"]
    assert devices.candidates("auto", available_devices=["CPU"]) == ["CPU"]
    assert devices.candidates("auto", available_devices=["NPU"]) == ["NPU", "CPU"]


def test_candidates_respects_custom_order_for_gpu_only_models():
    assert devices.candidates(
        "auto", order=("GPU", "CPU"), available_devices=["CPU", "GPU.0", "NPU"]
    ) == ["GPU", "CPU"]
    assert devices.candidates("auto", order=("GPU", "CPU"), available_devices=["CPU", "NPU"]) == [
        "CPU"
    ]


def test_candidates_explicit_device_keeps_fallback_tail():
    assert devices.candidates("NPU", available_devices=["CPU", "GPU.0", "NPU"]) == [
        "NPU",
        "GPU",
        "CPU",
    ]
    assert devices.candidates("NPU", available_devices=["CPU"]) == ["NPU", "CPU"]
    assert devices.candidates("GPU", available_devices=["CPU", "GPU.0", "NPU"]) == ["GPU", "CPU"]
    assert devices.candidates("CPU", available_devices=["CPU", "GPU.0", "NPU"]) == ["CPU"]


def test_first_working_says_what_it_passed_over(caplog):
    def build(device):
        if device == "NPU":
            raise RuntimeError("Exception from core.cpp:1\nno compiler")
        return f"on {device}"

    found = devices.first_working("NPU", build, available_devices=["CPU", "GPU.0", "NPU"])
    assert found == ("GPU", "on GPU")
    assert caplog.messages == ["The model did not load on NPU: no compiler"]


def test_first_working_raises_the_last_error_when_nothing_works():
    def build(device):
        raise RuntimeError(f"{device} is broken")

    with pytest.raises(RuntimeError, match="CPU is broken"):
        devices.first_working("auto", build, available_devices=["CPU", "NPU"])


def test_available_falls_back_to_cpu_when_openvino_probing_fails(monkeypatch):
    def broken_core():
        raise RuntimeError("driver crash")

    fake_ov = ModuleType("openvino")
    fake_ov.Core = broken_core  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openvino", fake_ov)
    monkeypatch.setattr(ovfetch, "preload", lambda: [])
    assert devices.available() == ("CPU",)


def test_available_caches_openvino_enumeration(monkeypatch):
    calls = 0

    def fake_core():
        nonlocal calls
        calls += 1
        return SimpleNamespace(available_devices=["CPU", "GPU.0", "NPU"])

    fake_ov = ModuleType("openvino")
    fake_ov.Core = fake_core  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openvino", fake_ov)
    monkeypatch.setattr(ovfetch, "preload", lambda: [])

    assert devices.available() == ("CPU", "GPU.0", "NPU")
    assert devices.available() == ("CPU", "GPU.0", "NPU")
    assert calls == 1


def test_synthesizer_falls_back_through_npu_gpu_cpu_on_compile_failure(monkeypatch, tmp_path):
    tried: list[str] = []

    class FakePipeline:
        def __init__(self, model_dir, device, **kwargs):
            tried.append(device)
            if device != "CPU":
                raise RuntimeError(f"{device} compile failed")
            self.device = device

    fake_genai = ModuleType("openvino_genai")
    fake_genai.Text2SpeechPipeline = FakePipeline  # type: ignore[attr-defined]
    fake_ov = ModuleType("openvino")
    fake_espeak = ModuleType("espeakng_loader")
    fake_espeak.get_library_path = lambda: "/libespeak.so"  # type: ignore[attr-defined]
    fake_espeak.get_data_path = lambda: "/espeak-data"  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "openvino_genai", fake_genai)
    monkeypatch.setitem(sys.modules, "openvino", fake_ov)
    monkeypatch.setitem(sys.modules, "espeakng_loader", fake_espeak)
    monkeypatch.setattr(tts, "ensure_model", lambda *a, **kw: tmp_path)
    monkeypatch.setattr(ovfetch, "preload", lambda: [])
    monkeypatch.setattr(devices, "available", lambda: ("CPU", "GPU.0", "NPU"))

    synth = tts.Synthesizer("auto", model_dir=tmp_path)
    assert tried == ["NPU", "GPU", "CPU"]
    assert synth.device == "CPU"


def test_smollm3_falls_back_through_npu_gpu_cpu_on_compile_failure(monkeypatch, tmp_path):
    tried: list[str] = []

    class FakeLLM:
        def __init__(self, directory, device, **kwargs):
            tried.append(device)
            if device == "NPU":
                raise RuntimeError("NPU compile failed")

    fake_genai = ModuleType("openvino_genai")
    fake_genai.LLMPipeline = FakeLLM  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "openvino_genai", fake_genai)
    monkeypatch.setattr(translate, "is_downloaded", lambda directory=None: True)
    monkeypatch.setattr(ovfetch, "preload", lambda: [])
    monkeypatch.setattr(devices, "available", lambda: ("CPU", "GPU.0", "NPU"))

    smol = translate.SmolLM3("auto", directory=tmp_path)
    assert tried == ["NPU", "GPU"]
    assert smol.device == "GPU"
