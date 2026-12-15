"""Split a Markdown file with simple `key: value` frontmatter into (dict, body)."""

from pathlib import Path


def split(path):
    """Return ({key: value}, body) for the file at path; raise ValueError without frontmatter."""
    text = Path(path).read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        raise ValueError(f"{path}: no frontmatter")
    end = lines.index("---", 1)
    fields = {}
    for line in lines[1:end]:
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields, "\n".join(lines[end + 1 :])
