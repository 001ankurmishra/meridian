from pathlib import Path

from scripts.check_docs import check


def test_local_links_paths_and_plans(tmp_path: Path) -> None:
    doc = tmp_path / "README.md"
    doc.write_text(
        "# Test heading\n[good](#test-heading) `README.md` PLANNED `src/future.py`\n"
        "[bad](missing.md) ![img](gone.png) `src/absent.py` [bad](#missing)\n"
    )
    assert sorted(e.split()[-1] for e in check(tmp_path, doc)) == [
        "#missing",
        "gone.png",
        "missing.md",
        "src/absent.py",
    ]
