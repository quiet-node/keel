"""Line-based readers for GitHub workflow files, since the standard library has no YAML parser.

They rely on the layout Keel's workflows use: two-space indentation, one key per line, steps written
as `      - ` items, and `run: |` block scalars.
"""

import re


def indent_of(line):
    """Return the number of leading spaces of line."""
    return len(line) - len(line.lstrip(" "))


def top_block(text, key):
    """Return the lines nested under the top-level key, up to the next top-level key."""
    lines = text.splitlines()
    start = lines.index(f"{key}:")
    block = []
    for line in lines[start + 1 :]:
        if line.strip() and not line.startswith((" ", "#")):
            break
        block.append(line)
    return block


def child_keys(lines, depth):
    """Return the mapping keys that sit exactly depth spaces from the left edge in lines."""
    keys = []
    for line in lines:
        found = re.match(rf"^ {{{depth}}}([\w.-]+):", line)
        if found:
            keys.append(found.group(1))
    return keys


def block_under(lines, header):
    """Return the lines nested under the first line that equals header once stripped."""
    for number, line in enumerate(lines):
        if line.strip() == header:
            nested = []
            for following in lines[number + 1 :]:
                if following.strip() and indent_of(following) <= indent_of(line):
                    break
                nested.append(following)
            return nested
    return []


def mapping(lines):
    """Return {key: value} for the `key: value` lines of lines, with scalar values only."""
    return dict(re.findall(r"^\s+([\w-]+):\s*(\S.*?)\s*$", "\n".join(lines), re.M))


def flow_list(value):
    """Return the items of a one-line flow list such as `[opened, edited]`."""
    return [item.strip() for item in value.strip().removeprefix("[").removesuffix("]").split(",") if item.strip()]


def split_jobs(text):
    """Return {job name: its lines} for the jobs of the workflow."""
    jobs, name = {}, None
    for line in top_block(text, "jobs"):
        heading = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if heading:
            name = heading.group(1)
            jobs[name] = []
        elif name is not None:
            jobs[name].append(line)
    return jobs


def split_steps(job_lines):
    """Return the steps of a job as a list of line lists."""
    steps = []
    for line in block_under(job_lines, "steps:"):
        if re.match(r"^      - ", line):
            steps.append([])
        if steps:
            steps[-1].append(line)
    return steps


def run_blocks(lines):
    """Return the text of every `run:` value, one string each, whether inline or a block scalar."""
    blocks = []
    for index, line in enumerate(lines):
        found = re.match(r"^(\s*(?:- )?)run:\s*(.*)$", line)
        if not found:
            continue
        key_column, value = len(found.group(1)), found.group(2)
        if not value.startswith(("|", ">")):
            blocks.append(value)
            continue
        body = []
        for following in lines[index + 1 :]:
            if following.strip() and indent_of(following) <= key_column:
                break
            body.append(following)
        blocks.append("\n".join(body))
    return blocks


def uses_values(lines):
    """Return the value of every `uses:` line, comment included."""
    return [m.group(1).strip() for line in lines if (m := re.match(r"^\s*(?:- )?uses:\s*(\S.*)$", line))]
