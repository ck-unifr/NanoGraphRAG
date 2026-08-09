"""Package-level smoke tests."""

import nanographrag


def test_package_exposes_version() -> None:
    assert nanographrag.__version__ == "0.1.0"
