import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


@pytest.mark.unit
@pytest.mark.skipif(NODE is None, reason="Install Node to run the DOM harness")
def test_ui_renders_markup_as_text_and_only_submits_the_question():
    result = subprocess.run(
        [
            NODE,
            Path(__file__).with_name("web_render_check.js"),
            ROOT / "src/northstar_rag/web/assets/app.js",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
