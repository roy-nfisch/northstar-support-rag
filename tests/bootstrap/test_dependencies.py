"""CPU source and wheel coverage checks against the committed lock contract."""

from pathlib import Path
import tomllib
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_cpu_source_is_explicit_and_gpu_packages_are_absent():
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text())
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    assert settings["tool"]["uv"]["sources"]["torch"] == {"index": "pytorch-cpu"}
    index = next(item for item in settings["tool"]["uv"]["index"] if item["name"] == "pytorch-cpu")
    assert index["url"] == "https://download.pytorch.org/whl/cpu" and index["explicit"] is True
    names = {package["name"] for package in lock["package"]}
    assert not {name for name in names if name.startswith(("nvidia-", "cuda-")) or name == "triton"}
    assert not {name for name in names if name.startswith("langchain")}
    assert "torchvision" not in names and "torchaudio" not in names


@pytest.mark.unit
def test_python313_cpu_wheels_cover_the_intended_platforms():
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    torch = [package for package in lock["package"] if package["name"] == "torch"]
    assert all(package["source"]["registry"] == "https://download.pytorch.org/whl/cpu" for package in torch)
    wheels = [unquote(wheel["url"]) for package in torch for wheel in package["wheels"]]
    for platform in ("manylinux_2_28_aarch64", "manylinux_2_28_x86_64", "macosx_14_0_arm64"):
        assert any("cp313-cp313-" + platform in url for url in wheels), platform
    assert all("+cpu" in url for url in wheels if "manylinux" in url)
