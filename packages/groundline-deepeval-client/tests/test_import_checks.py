"""What the package needs from DeepEval, and what it says when that's missing.

The package doesn't install DeepEval: it checks the installed version when it
is imported. The import checks run in a fresh Python process, because this
test run has already imported the package.
"""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from groundline_deepeval_client._compat import check_deepeval_version

PACKAGE_DIR = Path(__file__).resolve().parents[1]
INSTALL_COMMAND = 'pip install "deepeval>=3.7,<5"'

# Run in the child process before importing the package. It makes
# `importlib.metadata` report DeepEval as missing, or as the version in
# FAKE_VERSION, and with no version given also stops `import deepeval`.
CHILD = """
import importlib.metadata as metadata
import json
import sys

FAKE_VERSION = {version!r}
real_from_name = metadata.Distribution.from_name.__func__


class FakeDeepEval(metadata.Distribution):
    def read_text(self, filename):
        if filename != "METADATA":
            return None
        return f"Name: deepeval\\nVersion: {{FAKE_VERSION}}\\n"

    def locate_file(self, path):
        raise FileNotFoundError(path)


def from_name(cls, name):
    if name.lower().replace("_", "-") != "deepeval":
        return real_from_name(cls, name)
    if FAKE_VERSION is None:
        raise metadata.PackageNotFoundError(name)
    return FakeDeepEval()


class NoDeepEval:
    def find_spec(self, name, path=None, target=None):
        if name == "deepeval" or name.startswith("deepeval."):
            raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
        return None


metadata.Distribution.from_name = classmethod(from_name)
if FAKE_VERSION is None:
    sys.meta_path.insert(0, NoDeepEval())
try:
    import groundline_deepeval_client
except BaseException as error:
    is_import_error = isinstance(error, ImportError)
    outcome = {{"is_import_error": is_import_error, "message": str(error)}}
else:
    outcome = {{"is_import_error": False, "message": "the import succeeded"}}
print(json.dumps(outcome))
"""


def import_in_a_fresh_process(tmp_path: Path, version: str | None) -> dict[str, object]:
    finished = subprocess.run(
        [sys.executable, "-c", CHILD.format(version=version)],
        capture_output=True,
        text=True,
        cwd=tmp_path,
        timeout=60,
    )
    assert finished.returncode == 0, finished.stderr
    return json.loads(finished.stdout.strip().splitlines()[-1])


def test_importing_without_deepeval_says_how_to_install_it(tmp_path: Path):
    outcome = import_in_a_fresh_process(tmp_path, version=None)
    assert outcome["is_import_error"] is True, outcome
    assert INSTALL_COMMAND in str(outcome["message"]), outcome


def test_importing_with_an_unsupported_deepeval_names_its_version(tmp_path: Path):
    outcome = import_in_a_fresh_process(tmp_path, version="5.0.0")
    assert outcome["is_import_error"] is True, outcome
    assert "5.0.0" in str(outcome["message"]), outcome
    assert INSTALL_COMMAND in str(outcome["message"]), outcome


@pytest.mark.parametrize("version", ["3.7.0", "4.3.7", "4.99.99"])
def test_deepeval_from_3_7_up_to_5_is_accepted(version: str):
    check_deepeval_version(version)


@pytest.mark.parametrize("version", ["3.6.99", "5.0.0", "5.0.0b1"])
def test_deepeval_before_3_7_or_from_5_is_refused(version: str):
    with pytest.raises(ImportError) as raised:
        check_deepeval_version(version)
    assert version in str(raised.value), str(raised.value)


def requirement_names(requirements: list[str]) -> set[str]:
    """The names of the requirements, normalized the way pip compares them."""
    names: set[str] = set()
    for requirement in requirements:
        name = re.split(r"[<>=!~\[ ;]", requirement, maxsplit=1)[0]
        names.add(re.sub(r"[-_.]+", "-", name).lower())
    return names


def test_the_package_needs_only_the_sdk_so_installing_it_leaves_deepeval_alone():
    project = tomllib.loads((PACKAGE_DIR / "pyproject.toml").read_text())["project"]
    assert project["name"] == "groundline-deepeval-client"
    assert project["requires-python"] == ">=3.13"
    assert requirement_names(project["dependencies"]) == {"groundline-client"}
    assert "optional-dependencies" not in project
