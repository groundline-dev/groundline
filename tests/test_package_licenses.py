"""Check that every package in packages/ ships groundline's license.

Apache-2.0 requires every copy of the code to come with the license, so each
package's wheel and sdist need the LICENSE and NOTICE files and the license
in their metadata. A package builds from its own folder, so it needs its own
copies of the root files. The tests look through packages/ instead of a list
of names, so a new package is checked as soon as it's added.

A package's NOTICE is the root NOTICE's first paragraph. The rest of the root
NOTICE credits test fixtures that stay in this repository and aren't in any
package.
"""

import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = sorted(path.parent for path in (ROOT / "packages").glob("*/pyproject.toml"))


def test_the_packages_folder_has_packages():
    # Without this, a moved folder would leave the tests below with nothing to check.
    assert PACKAGES


@pytest.mark.parametrize("package", PACKAGES, ids=lambda path: path.name)
def test_a_package_declares_the_license_and_ships_both_files(package: Path):
    project = tomllib.loads((package / "pyproject.toml").read_text())["project"]
    assert project.get("license") == "Apache-2.0"
    assert project.get("license-files") == ["LICENSE", "NOTICE"]


@pytest.mark.parametrize("package", PACKAGES, ids=lambda path: path.name)
def test_a_package_has_the_root_license_and_notice(package: Path):
    assert (package / "LICENSE").read_text() == (ROOT / "LICENSE").read_text()
    first_paragraph = (ROOT / "NOTICE").read_text().split("\n\n")[0]
    assert (package / "NOTICE").read_text().strip() == first_paragraph.strip()
