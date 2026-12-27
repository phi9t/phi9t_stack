"""Compare three isolated installs without using installer code or manifests."""

import argparse
import json
import re
import stat
from pathlib import Path
from urllib.parse import unquote, urlsplit


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def files(root):
    tree = {}
    for path in root.rglob("*"):
        require(not path.is_symlink(), f"unexpected symlink {path}")
        if path.is_file():
            tree[path.relative_to(root)] = (
                stat.S_IMODE(path.stat().st_mode),
                path.read_bytes(),
            )
    return tree


def methods(tree):
    return {path for path in tree if path.name in ("SKILL.md", "METHOD.md")}


def entrypoints(tree):
    return {path for path in tree if path.name == "SKILL.md"}


def walk(root, tree):
    """Follow ordinary inline file links from this catalog's actual router."""
    todo = [Path("phi9t/SKILL.md")]
    seen = set()
    while todo:
        page = todo.pop()
        if page in seen:
            continue
        seen.add(page)
        # This is a reachability probe for the shipped Markdown, not a general parser.
        body = re.sub(r"(?ms)^```.*?^```[ \t]*$", "", tree[page][1].decode())
        for raw in re.findall(r"\]\(([^\s)]+)", body):
            url = urlsplit(raw.strip("<>"))
            if url.scheme or url.netloc or not url.path:
                continue
            link = (root / page.parent / unquote(url.path)).resolve().relative_to(root)
            require(link in tree, f"{page} points to missing {link}")
            if link.suffix == ".md":
                todo.append(link)
    missing = methods(tree) - seen
    require(not missing, f"unreachable methods {sorted(missing)}")
    return len(methods(tree))


def compare(full, focused):
    primary = {p for p in entrypoints(full) if len(p.parts) == 2}
    require(
        entrypoints(focused) == primary, "different top-level entrypoints or extra leaf"
    )
    nested = entrypoints(full) - primary
    mapping = {p: p.with_name("METHOD.md") if p in nested else p for p in full}
    require(
        set(mapping.values()) == set(focused) and len(full) == len(focused),
        "different file set",
    )
    for old, new in mapping.items():
        mode, content = full[old]
        actual_mode, actual = focused[new]
        require(mode == actual_mode, f"mode changed for {new}")
        if old.suffix == ".md" and content != actual:
            # Existing literal references to METHOD.md remain permitted on both sides.
            content = content.replace(b"METHOD.md", b"SKILL.md")
            actual = actual.replace(b"METHOD.md", b"SKILL.md")
        require(content == actual, f"content changed for {new}")


def main():
    args = argparse.ArgumentParser(description=__doc__)
    for name in ("original", "full", "focused"):
        args.add_argument(name, type=Path)
    roots = {
        name: (path / "skills").resolve()
        for name, path in vars(args.parse_args()).items()
    }
    trees = {name: files(root) for name, root in roots.items()}
    original = entrypoints(trees["original"])
    revised = entrypoints(trees["full"])
    require(
        original == revised, f"changed method inventory {sorted(original ^ revised)}"
    )
    compare(trees["full"], trees["focused"])
    report = {}
    for name, tree in trees.items():
        reading = ["phi9t/SKILL.md", "phi9t-explain/SKILL.md"]
        if name == "original":
            reading.extend(
                ["phi9t-pstack/SKILL.md", "phi9t-pstack/poteto-mode/SKILL.md"]
            )
        report[name] = {
            "files": len(tree),
            "entrypoints": len(entrypoints(tree)),
            "relative_path_bytes": sum(len(str(p).encode()) for p in entrypoints(tree)),
            "reachable_methods": walk(roots[name], tree),
            "router_bytes": len(tree[Path(reading[0])][1]),
            "specified_reading_bytes": sum(len(tree[Path(p)][1]) for p in reading),
        }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
