#!/usr/bin/env python3
"""upload_local_docs.py 的自测（只依赖 Python 标准库）。

用临时目录里的假 lark-cli 验证：
- 类型/大小/目标/--name 预检；
- apply 串行、逐文件切换工作目录、始终传相对路径；
- --stage 的复制、命名与清理；
- 失败继续、授权错误停止、路径保护停止、异步 pending 的退出码与报告；
- plan 不调用 lark-cli，apply 才调用。

用法：
    python3 selftest.py
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "upload_local_docs.py"

FAKE_CLI = r'''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path
from typing import Optional

args = sys.argv[1:]
log_path = os.environ["FAKE_LARK_LOG"]


def get(flag):
    if flag in args:
        index = args.index(flag)
        return args[index + 1] if index + 1 < len(args) else ""
    return None


file_arg = get("--file")
name = get("--name") or ""
cwd = os.getcwd()
file_path = Path(file_arg or "")
entry = {
    "argv": args,
    "cwd": cwd,
    "file_arg": file_arg,
    "name": name,
    "doc_type": get("--type"),
    "file_exists": file_path.exists() if file_arg else False,
    "file_size": file_path.stat().st_size if file_arg and file_path.exists() else None,
}
if file_arg and file_path.exists():
    try:
        entry["file_head"] = file_path.read_text(encoding="utf-8", errors="ignore")[:500]
    except OSError:
        entry["file_head"] = ""
with open(log_path, "a", encoding="utf-8") as stream:
    stream.write(json.dumps(entry, ensure_ascii=False) + "\n")


def error(kind, subtype, message, **extra):
    payload = {
        "ok": False,
        "identity": get("--as") or "user",
        "error": {"type": kind, "subtype": subtype, "message": message},
    }
    payload["error"].update(extra)
    print(json.dumps(payload, ensure_ascii=False), file=sys.stderr)
    raise SystemExit(1)


if file_arg and file_arg.startswith("/"):
    error("validation", "unsafe_file_path", "unsafe file path: absolute path not allowed")
if file_arg and not file_path.exists():
    error("validation", "not_found", "file not found")

if name.startswith("denied"):
    error("validation", "invalid_argument",
          "--file is inside a directory, which is protected by the built-in denylist")
if name.startswith("auth"):
    error("authorization", "missing_scope", "missing scope", missing_scopes=["drive:file:upload"])
if name.startswith("bad"):
    error("validation", "invalid_argument", "simulated upload failure")
if name == "jobfailed":
    print(json.dumps({"ok": True, "identity": get("--as") or "user", "data": {
        "ready": False,
        "job_status": 3,
        "job_error_msg": "simulated import terminal failure",
        "ticket": "ticket_failed",
    }}, ensure_ascii=False))
    raise SystemExit(0)

identity = get("--as") or "user"
if name == "pending":
    data = {
        "ready": False,
        "timed_out": True,
        "ticket": "ticket_123",
        "next_command": "lark-cli drive +task_result --scenario import --ticket ticket_123 --as user",
    }
elif get("--type"):
    data = {
        "ready": True,
        "token": "doc_" + name,
        "url": "https://example.feishu.cn/docx/doc_" + name,
        "job_status": 0,
        "job_error_msg": "success",
        "permission_grant": {"status": "granted", "perm": "full_access"},
    }
else:
    data = {
        "file_token": "box_" + name.replace(" ", "_"),
        "url": "https://example.feishu.cn/file/box_" + name.replace(" ", "_"),
    }
print(json.dumps({"ok": True, "identity": identity, "data": data}, ensure_ascii=False))
'''


def make_fake_cli(directory: Path) -> None:
    bin_dir = directory / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "lark-cli"
    fake.write_text(FAKE_CLI, encoding="utf-8")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def write_file(path: Path, content: str = "x\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class UploadLocalDocsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="lark-local-upload-test-")
        self.root = Path(self._tmp.name)
        self.log = self.root / "lark-calls.jsonl"
        make_fake_cli(self.root)
        self.env = os.environ.copy()
        self.env["PATH"] = f"{self.root / 'bin'}{os.pathsep}{self.env.get('PATH', '')}"
        self.env["FAKE_LARK_LOG"] = str(self.log)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def run_script(self, *args: str, cwd: Optional[Path] = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=str(cwd or self.root),
            env=self.env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def calls(self):
        if not self.log.exists():
            return []
        return [
            json.loads(line)
            for line in self.log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def assert_report(self, proc: subprocess.CompletedProcess) -> dict:
        payload = json.loads(proc.stdout)
        self.assertIsInstance(payload, dict)
        return payload

    def test_help(self) -> None:
        proc = self.run_script("--help")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("plan", proc.stdout)
        self.assertIn("apply", proc.stdout)

    def test_plan_maps_import_types_and_rejects_ambiguity(self) -> None:
        doc = write_file(self.root / "docs" / "a.docx")
        xlsx = write_file(self.root / "docs" / "b.xlsx")
        csv = write_file(self.root / "docs" / "c.csv")

        proc = self.run_script(
            "plan", "--mode", "import", "--as", "user",
            "--folder-token", "fld_test", str(doc), str(xlsx), str(csv),
        )
        self.assertEqual(proc.returncode, 1)
        report = self.assert_report(proc)
        statuses = {Path(item["source"]).name: item["status"] for item in report["items"]}
        self.assertEqual(statuses, {"a.docx": "planned", "b.xlsx": "invalid", "c.csv": "invalid"})
        self.assertTrue(any("spreadsheet-as" in item.get("error", "") for item in report["items"]))
        self.assertEqual(self.calls(), [], "plan 不应调用 lark-cli")

        proc = self.run_script(
            "plan", "--mode", "import", "--as", "user",
            "--folder-token", "fld_test", "--spreadsheet-as", "bitable",
            str(doc), str(xlsx), str(csv),
        )
        self.assertEqual(proc.returncode, 0)
        report = self.assert_report(proc)
        self.assertEqual(
            [item["doc_type"] for item in report["items"]],
            ["docx", "bitable", "bitable"],
        )
        self.assertTrue(report["ok"])
        self.assertEqual(self.calls(), [])

    def test_plan_rejects_pdf_and_invalid_targets(self) -> None:
        pdf = write_file(self.root / "a.pdf")
        proc = self.run_script(
            "plan", "--mode", "import", "--as", "user", str(pdf),
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("不支持导入的扩展名", self.assert_report(proc)["items"][0]["error"])

        proc = self.run_script(
            "plan", "--mode", "import", "--as", "user",
            "--wiki-token", "wik_test", str(write_file(self.root / "b.docx")),
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("wiki", self.assert_report(proc)["errors"][0])

        proc = self.run_script(
            "plan", "--mode", "raw", "--as", "user", "--folder-token", "", str(pdf),
        )
        self.assertEqual(proc.returncode, 1)
        report = self.assert_report(proc)
        self.assertEqual(report["target"]["kind"], "invalid")
        self.assertTrue(report["errors"])

    def test_report_path_cannot_overwrite_source(self) -> None:
        source = write_file(self.root / "source.md")
        proc = self.run_script(
            "plan", "--mode", "raw", "--as", "user",
            "--report", str(source), str(source),
        )
        self.assertEqual(proc.returncode, 1)
        report = self.assert_report(proc)
        self.assertTrue(any("--report" in error for error in report["errors"]))
        self.assertEqual(source.read_text(encoding="utf-8"), "x\n")

    def test_plan_name_only_supports_one_file(self) -> None:
        first = write_file(self.root / "a.md")
        second = write_file(self.root / "b.md")
        proc = self.run_script(
            "plan", "--mode", "raw", "--as", "user", "--name", "renamed.md",
            str(first), str(second),
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("--name", self.assert_report(proc)["errors"][0])

    def test_plan_size_limit(self) -> None:
        big = self.root / "big.md"
        big.write_text("", encoding="utf-8")
        with big.open("rb+") as stream:
            stream.truncate(21 * 1024 * 1024)
        proc = self.run_script(
            "plan", "--mode", "import", "--as", "user", str(big),
        )
        self.assertEqual(proc.returncode, 1)
        self.assertIn("上限", self.assert_report(proc)["items"][0]["error"])

    def test_apply_raw_is_serial_and_uses_each_parent_as_cwd(self) -> None:
        first = write_file(self.root / "docs" / "one.md")
        second = write_file(self.root / "other" / "two.md")
        report_path = self.root / "out" / "report.json"
        proc = self.run_script(
            "apply", "--mode", "raw", "--as", "user",
            "--folder-token", "fld_test", "--report", str(report_path),
            str(first), str(second),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.assert_report(proc)
        self.assertEqual(report["summary"]["succeeded"], 2)
        self.assertTrue(report["ok"])

        calls = self.calls()
        self.assertEqual(len(calls), 2)
        self.assertEqual([call["file_arg"] for call in calls], ["./one.md", "./two.md"])
        self.assertEqual(
            [Path(call["cwd"]) for call in calls],
            [self.root / "docs", self.root / "other"],
        )
        for call in calls:
            self.assertTrue(call["file_exists"])
            self.assertFalse(Path(call["file_arg"]).is_absolute())
            self.assertEqual(call["name"], Path(call["file_arg"]).name)
            self.assertEqual(call["doc_type"], None)

        saved = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(saved, report)

    def test_apply_import_passes_type_and_name(self) -> None:
        doc = write_file(self.root / "docs" / "report.docx")
        proc = self.run_script(
            "apply", "--mode", "import", "--as", "user",
            "--folder-token", "fld_test", "--name", "季度报告", str(doc),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.assert_report(proc)
        self.assertEqual(report["summary"]["succeeded"], 1)
        self.assertTrue(report["items"][0]["url"].endswith("/doc_季度报告"))
        calls = self.calls()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["name"], "季度报告")
        self.assertEqual(calls[0]["doc_type"], "docx")
        self.assertEqual(calls[0]["file_arg"], "./report.docx")

    def test_plan_path_naming_uses_relative_paths(self) -> None:
        project = self.root / "proj"
        doc = write_file(project / "docs" / "reports" / "a.md")
        sheet = write_file(project / "docs" / "reports" / "b.xlsx")

        proc = self.run_script(
            "plan", "--mode", "import", "--as", "user", str(doc),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.assert_report(proc)["items"][0]["name"], "a")

        proc = self.run_script(
            "plan", "--mode", "import", "--as", "user",
            "--name-mode", "path", "--name-root", str(project),
            "--spreadsheet-as", "sheet", str(doc), str(sheet),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.assert_report(proc)
        self.assertEqual(
            [item["name"] for item in report["items"]],
            ["docs__reports__a", "docs__reports__b"],
        )

        proc = self.run_script(
            "plan", "--mode", "raw", "--as", "user",
            "--name-mode", "path", "--name-root", str(project), str(doc),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.assert_report(proc)["items"][0]["name"], "docs__reports__a.md")

        proc = self.run_script(
            "plan", "--mode", "raw", "--as", "user",
            "--name-mode", "path", "--name-root", str(project),
            "--name", "explicit.md", str(doc),
        )
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(any("--name" in error for error in self.assert_report(proc)["errors"]))

    def test_default_titles_are_clean_and_duplicates_are_rejected(self) -> None:
        first = write_file(self.root / "a" / "same.md")
        second = write_file(self.root / "b" / "same.md")

        proc = self.run_script(
            "plan", "--mode", "import", "--as", "user", str(first), str(second),
        )
        self.assertEqual(proc.returncode, 1)
        report = self.assert_report(proc)
        self.assertTrue(any("目标标题重名" in error for error in report["errors"]))

        proc = self.run_script(
            "plan", "--mode", "import", "--as", "user",
            "--name-mode", "path", "--name-root", str(self.root),
            str(first), str(second),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.assert_report(proc)
        self.assertEqual([item["name"] for item in report["items"]], ["a__same", "b__same"])

    def test_strip_frontmatter_before_import(self) -> None:
        source = write_file(
            self.root / "reports" / "front.md",
            "---\ntitle: Demo\ndate: 2026-01-01\n---\n\n# Body\n\nHello\n",
        )
        proc = self.run_script(
            "apply", "--mode", "import", "--as", "user",
            "--strip-frontmatter", str(source),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        calls = self.calls()
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["file_head"].startswith("# Body"))
        self.assertNotIn("title: Demo", calls[0]["file_head"])

    def test_apply_stage_copies_exact_file_and_cleans_up(self) -> None:
        source = write_file(self.root / "a dir" / "my report.md")
        proc = self.run_script(
            "apply", "--mode", "raw", "--as", "user", "--stage", str(source),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = self.assert_report(proc)
        self.assertEqual(report["summary"]["succeeded"], 1)
        calls = self.calls()
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertEqual(call["name"], "my report.md")
        self.assertRegex(call["file_arg"], r"^\./upload-\d{4}\.md$")
        self.assertTrue(call["file_exists"])
        self.assertNotEqual(Path(call["cwd"]), source.parent)
        self.assertFalse(Path(call["cwd"]).exists(), "临时 stage 目录应在结束后清理")

    def test_apply_failure_continues_to_next_file(self) -> None:
        bad = write_file(self.root / "bad.md")
        good = write_file(self.root / "good.md")
        proc = self.run_script(
            "apply", "--mode", "raw", "--as", "user", str(bad), str(good),
        )
        self.assertEqual(proc.returncode, 2)
        report = self.assert_report(proc)
        self.assertEqual([item["status"] for item in report["items"]], ["failed", "succeeded"])
        self.assertEqual(len(self.calls()), 2)
        self.assertFalse(report["ok"])

    def test_apply_pending_returns_exit_3_and_ticket(self) -> None:
        pending = write_file(self.root / "pending.docx")
        proc = self.run_script(
            "apply", "--mode", "import", "--as", "user", str(pending),
        )
        self.assertEqual(proc.returncode, 3)
        report = self.assert_report(proc)
        self.assertEqual(report["summary"]["pending"], 1)
        item = report["items"][0]
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["ticket"], "ticket_123")
        self.assertIn("+task_result", item["next_command"])
        self.assertFalse(report["ok"])

    def test_apply_import_job_failure_returns_exit_2(self) -> None:
        failed = write_file(self.root / "jobfailed.docx")
        proc = self.run_script(
            "apply", "--mode", "import", "--as", "user", str(failed),
        )
        self.assertEqual(proc.returncode, 2)
        report = self.assert_report(proc)
        self.assertEqual(report["items"][0]["status"], "failed")
        self.assertIn("simulated import terminal failure", report["items"][0]["error"]["message"])
        self.assertFalse(report["ok"])

    def test_apply_authorization_error_stops_remaining(self) -> None:
        auth = write_file(self.root / "auth.docx")
        after = write_file(self.root / "after.docx")
        proc = self.run_script(
            "apply", "--mode", "import", "--as", "user", str(auth), str(after),
        )
        self.assertEqual(proc.returncode, 2)
        report = self.assert_report(proc)
        self.assertEqual([item["status"] for item in report["items"]], ["failed", "skipped"])
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(any("授权" in error for error in report["errors"]))

    def test_apply_path_policy_error_suggests_stage(self) -> None:
        denied = write_file(self.root / "denied.md")
        after = write_file(self.root / "after.md")
        proc = self.run_script(
            "apply", "--mode", "raw", "--as", "user", str(denied), str(after),
        )
        self.assertEqual(proc.returncode, 2)
        report = self.assert_report(proc)
        self.assertEqual([item["status"] for item in report["items"]], ["failed", "skipped"])
        self.assertEqual(len(self.calls()), 1)
        self.assertTrue(any("--stage" in error for error in report["errors"]))

    def test_missing_lark_cli_is_reported_without_upload(self) -> None:
        source = write_file(self.root / "a.md")
        env = self.env.copy()
        env["PATH"] = str(self.root / "empty-bin")
        Path(env["PATH"]).mkdir()
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), "apply", "--mode", "raw", "--as", "user", str(source)],
            cwd=str(self.root), env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
        )
        self.assertEqual(proc.returncode, 1)
        report = self.assert_report(proc)
        self.assertIn("lark-cli", report["errors"][0])
        self.assertEqual(report["summary"]["failed"], 1)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(UploadLocalDocsTest)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
