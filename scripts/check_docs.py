"""Check local Markdown targets and inline repository paths without network access."""

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

LINK = re.compile(r'\]\(<?([^\s)>]+)>?(?:\s+"[^"]*")?\)|^\s*\[[^]]+\]:\s*<?([^>\s]+)')
PATH = re.compile(
    r"(?:[.\w-]+/)+[.\w-]+/?|[.\w-]+\.(?:py|md|toml|ya?ml|jsonl?|lock|sh|txt|csv)"
    r"|Dockerfile|\.env\.example"
)


def anchors(file: Path) -> set[str]:
    seen: set[str] = set()
    for heading in re.findall(r"^#{1,6} +(.+)$", file.read_text(), re.M):
        base = re.sub(r"[^\w -]", "", heading.lower().strip()).replace(" ", "-")
        slug = base
        index = 0
        while slug in seen:
            index += 1
            slug = f"{base}-{index}"
        seen.add(slug)
    return seen


def check(root: Path, file: Path) -> list[str]:
    errors = []
    fence = False
    for i, line in enumerate(file.read_text().splitlines(), 1):
        if line.strip().startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence:
            continue
        targets = [(a or b, True) for a, b in LINK.findall(line)]
        for match in re.finditer(r"`([^`]+)`", line):
            value = match[1]
            if value.startswith(("feature/", "fix/")) or value in {
                ".init.json",
                ".started.json",
                "completed/success",
            }:
                # Historical branch names, generated suffixes and status notation.
                continue
            if PATH.fullmatch(value) and not line[: match.start()].endswith(
                ("PLANNED ", "EXTERNAL ", "GENERATED ", "HISTORICAL ")
            ):
                targets.append((value, False))
        for raw, link in targets:
            url = urlsplit(raw)
            if url.scheme in {"http", "https", "mailto"} or url.netloc:
                continue
            name = unquote(url.path)
            target = file.parent / name if name else file
            if not link:
                for directory in ("", "docs", "src/meridian", "tests", "alembic"):
                    candidate = root / directory / name
                    if candidate.exists():
                        target = candidate
                        break
                if not target.exists() and "/" not in name:
                    matches = list((root / "src").rglob(name))
                    if len(matches) == 1:
                        target = matches[0]
            if (
                not target.resolve().is_relative_to(root.resolve())
                or not target.exists()
                or (
                    url.fragment
                    and target.suffix == ".md"
                    and unquote(url.fragment) not in anchors(target)
                )
            ):
                errors.append(f"{file}:{i} missing {raw}")
    return errors


if __name__ == "__main__":
    files = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
                "*.md",
            ]
        )
        .decode()
        .split("\0")
    )
    errors = [e for f in files if f for e in check(Path("."), Path(f))]
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Checked {len(files) - 1} Markdown files")
