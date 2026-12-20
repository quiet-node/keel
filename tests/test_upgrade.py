"""Tests for skills/upgrade/upgrade.py with gh and claude stubbed and git run on temp repositories."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "upgrade"))

import upgrade  # noqa: E402

COMMIT_ENV = {
    "PATH": os.environ.get("PATH", os.defpath),
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
}


def write_files(root, files):
    """Write files, {relative path: text}, under root."""
    for path, text in files.items():
        place = root / path
        place.parent.mkdir(parents=True, exist_ok=True)
        place.write_text(text, encoding="utf-8")


def committed_tree(files_root):
    """Return the tree git commits for every file under files_root, ignored ones included."""
    with tempfile.TemporaryDirectory() as tmp:
        mirror = Path(tmp) / "mirror"
        shutil.copytree(files_root, mirror)
        for command in (["init", "-q"], ["add", "-A", "-f"], ["commit", "-q", "-m", "x"]):
            subprocess.run(["git", *command], cwd=mirror, env=COMMIT_ENV, capture_output=True, check=True)
        return subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=mirror, env=COMMIT_ENV, capture_output=True, text=True, check=True).stdout.strip()


def snapshot(root):
    """Return every path under root with its modification time, to show nothing was written there."""
    return sorted((str(path), path.lstat().st_mtime_ns) for path in [root, *root.rglob("*")])


class PluginTreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "plugin"
        write_files(self.root, {
            ".claude-plugin/plugin.json": '{"name": "keel", "version": "0.2.0"}\n',
            "skills/upgrade/upgrade.py": "print('hi')\n",
            "docs/guide.md": "# Guide\n",
            ".gitignore": "ignored.txt\n",
            "ignored.txt": "tracked although ignored\n",
        })  # fmt: skip
        (self.root / "skills" / "upgrade" / "upgrade.py").chmod(0o755)
        self.expected = committed_tree(self.root)

    def test_the_hash_is_the_tree_git_commits_for_the_same_files(self):
        self.assertEqual(upgrade.plugin_tree(self.root), self.expected)

    def test_files_the_install_or_python_add_and_user_git_settings_change_nothing(self):
        write_files(self.root, {
            ".in_use": "1\n",
            ".orphaned_at": "2026\n",
            "__pycache__/x.cpython-314.pyc": "x",
            "skills/upgrade/__pycache__/upgrade.cpython-314.pyc": "x",
        })  # fmt: skip
        config = self.tmp / "config"
        write_files(config, {"git/ignore": "*.md\n", "git/config": "[core]\n\tautocrlf = true\n"})
        bogus = {"XDG_CONFIG_HOME": str(config), "HOME": str(config), "GIT_DIR": str(self.tmp / "nowhere"), "GIT_INDEX_FILE": str(self.tmp / "index")}
        before = snapshot(self.root)
        with mock.patch.dict(os.environ, bogus):
            self.assertEqual(upgrade.plugin_tree(self.root), self.expected)
        self.assertEqual(snapshot(self.root), before, "nothing is written into the plugin root")
        self.assertFalse((self.tmp / "nowhere").exists())

    def test_an_edited_file_gives_another_hash(self):
        (self.root / "docs" / "guide.md").write_text("# Guide, edited\n", encoding="utf-8")
        self.assertNotEqual(upgrade.plugin_tree(self.root), self.expected)


if __name__ == "__main__":
    unittest.main()
