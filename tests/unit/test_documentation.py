from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree

PROJECT_ROOT = Path(__file__).resolve().parents[2]
PRIMARY_DOCUMENTS = (
    PROJECT_ROOT / "README.md",
    PROJECT_ROOT / "docs" / "README.md",
    PROJECT_ROOT / "docs" / "architecture.md",
    PROJECT_ROOT / "docs" / "graphrag-design.md",
    PROJECT_ROOT / "docs" / "extending.md",
    PROJECT_ROOT / "docs" / "testing.md",
)
MARKDOWN_LINK = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")


def test_readme_presents_the_project_logo_and_learning_design() -> None:
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    assert "docs/assets/nanographrag-logo.svg" in readme
    assert "docs/graphrag-design.md" in readme


def test_logo_is_an_accessible_scalable_vector() -> None:
    logo_path = PROJECT_ROOT / "docs" / "assets" / "nanographrag-logo.svg"

    root = ElementTree.parse(logo_path).getroot()

    assert root.tag.endswith("svg")
    assert root.get("viewBox")
    assert any(child.tag.endswith("title") and child.text for child in root)


def test_primary_documentation_has_no_broken_local_links() -> None:
    missing: list[str] = []

    for document in PRIMARY_DOCUMENTS:
        content = document.read_text(encoding="utf-8")
        for raw_target in MARKDOWN_LINK.findall(content):
            target = raw_target.strip().strip("<>").split("#", maxsplit=1)[0]
            if not target or "://" in target or target.startswith("mailto:"):
                continue
            resolved = (document.parent / target).resolve()
            if not resolved.exists():
                missing.append(f"{document.relative_to(PROJECT_ROOT)} -> {target}")

    assert not missing, "Broken local documentation links:\n" + "\n".join(missing)
