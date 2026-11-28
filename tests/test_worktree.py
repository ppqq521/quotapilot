"""Worktree isolation, Red-Zone hook, registry and approval helper tests."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fleet_hub import worktree


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        capture_output=True,
        text=True,
        check=True,
    )


class TestWorktreeHelpers(unittest.TestCase):
    def test_resolve_repo_map_and_archive_status(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fleet-wt-") as td:
            hub = Path(td)
            registry = hub / "_REGISTRY.md"
            registry.write_text(
                "# AI-Projects Registry\n\n"
                "| 项目名称 | 本地仓库路径 | 云端协同目录 | 状态摘要 | 更新时间 |\n"
                "|---|---|---|---|---|\n"
                "| demo | `/tmp/demo` | `/tmp/cloud` | ok | 2026-01-01 |\n",
                encoding="utf-8",
            )
            mapping = worktree.resolve_repo_map(hub)
            self.assertEqual(mapping["demo"]["local_path"], "/tmp/demo")
            self.assertEqual(mapping["demo"]["cloud_path"], "/tmp/cloud")

            ai_dir = hub / "demo"
            ai_dir.mkdir()
            (ai_dir / "STATUS.md").write_text("## 近期已完成事项\n", encoding="utf-8")
            (ai_dir / "INBOX.md").write_text("TASK BLOCK\n", encoding="utf-8")
            task = {
                "task_id": "t1", "title": "Demo task", "branch_name": "bot/demo",
                "head_sha": "abcdef123456", "raw_markdown": "TASK BLOCK",
            }
            worktree._archive_inbox_and_update_status(ai_dir, hub, "demo", task)
            status = (ai_dir / "STATUS.md").read_text(encoding="utf-8")
            inbox = (ai_dir / "INBOX.md").read_text(encoding="utf-8")
            reg = registry.read_text(encoding="utf-8")
            self.assertIn("Fleet Approved", status)
            self.assertIn("abcdef12", status)
            self.assertIn("ARCHIVED", inbox)
            self.assertIn("2026-", reg)

    def test_install_hook_and_create_isolated_worktree(self) -> None:
        with tempfile.TemporaryDirectory(prefix="fleet-wt-") as td:
            root = Path(td)
            repo = root / "repo"
            repo.mkdir()
            _git(repo, "init", "-q", "-b", "main")
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            _git(repo, "add", "a.txt")
            _git(repo, "commit", "-q", "-m", "base")
            hub = root / "hub"
            (hub / "demo").mkdir(parents=True)
            (hub / "_REGISTRY.md").write_text("", encoding="utf-8")

            with patch("fleet_hub.worktree.WORKTREES_ROOT", root / "worktrees"):
                wt, branch, base_sha = worktree.create_isolated_worktree(repo, hub, "demo", "slug1")
                self.assertTrue(wt.is_dir())
                self.assertEqual(branch, "bot/slug1")
                self.assertEqual(base_sha, _git(repo, "rev-parse", "HEAD").stdout.strip())
                self.assertTrue((wt / ".ai").is_symlink())
                hook = repo / ".git" / "hooks" / "pre-push"
                self.assertTrue(hook.exists())
                first = hook.read_text(encoding="utf-8")
                worktree.install_redzone_pre_push_hook(repo)
                self.assertEqual(hook.read_text(encoding="utf-8"), first)
                self.assertIn("FLEET_REDZONE_GUARD", first)
                self.assertIn("bot/*", first)

    def test_approve_rejects_missing_repo_and_mismatched_worktree(self) -> None:
        class FakeDB:
            def __init__(self, task):
                self.task = task

            def get_task(self, task_id):
                return self.task

            def add_event(self, *args):
                pass

            def update_task_fields(self, *args, **kwargs):
                pass

        task = {
            "status": "AWAITING_APPROVAL", "head_sha": "a" * 40,
            "project_repo_path": "/nonexistent/repo", "worktree_path": "",
            "branch_name": "bot/x", "project": "demo",
        }
        ok, msg = worktree.approve_task(FakeDB(task), Path("/tmp"), "t1")
        self.assertFalse(ok)
        self.assertIn("主仓库不存在", msg)

        with tempfile.TemporaryDirectory(prefix="fleet-wt-") as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            _git(repo, "init", "-q", "-b", "main")
            (repo / "a.txt").write_text("a\n", encoding="utf-8")
            _git(repo, "add", "a.txt")
            _git(repo, "commit", "-q", "-m", "base")
            sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
            wt = Path(td) / "wt"
            _git(repo, "worktree", "add", "-q", "-b", "bot/x", str(wt), sha)
            (wt / "b.txt").write_text("b\n", encoding="utf-8")
            _git(wt, "add", "b.txt")
            _git(wt, "commit", "-q", "-m", "advance")
            task = {
                "status": "AWAITING_APPROVAL", "head_sha": sha,
                "project_repo_path": str(repo), "worktree_path": str(wt),
                "branch_name": "bot/x", "project": "demo",
            }
            ok, msg = worktree.approve_task(FakeDB(task), Path(td), "t1")
            self.assertFalse(ok)
            self.assertIn("不一致", msg)


if __name__ == "__main__":
    unittest.main()
