from pathlib import Path

import pytest

import voicemaildetector

tomllib = pytest.importorskip("tomllib")


def test_version_matches_pyproject():
    pyproject = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    assert voicemaildetector.__version__ == pyproject["project"]["version"]
