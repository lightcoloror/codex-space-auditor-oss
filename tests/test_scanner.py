import io
import json
import os
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from codex_space_auditor import ScanLimitExceeded, audit
from codex_space_auditor.__main__ import main
from codex_space_auditor.scanner import MAX_LINE_BYTES, is_link

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root / "sessions"
        self.folder.mkdir()
        self.file = self.folder / "hidden-title.jsonl"

    def test_sample_has_one_repeated_image_across_two_buckets(self):
        result = audit(EXAMPLES, images=True)
        self.assertEqual(
            result["images"],
            {
                "records": 3,
                "occurrences": 3,
                "encoded_bytes": 12,
                "duplicate_encoded_bytes": 4,
            },
        )
        self.assertTrue(result["complete"])
        self.assertEqual(result["unique_file_bytes"], result["logical_bytes"])
        self.assertEqual([b["files"] for b in result["buckets"].values()], [1, 1, 1])

    def test_default_does_not_open_payloads(self):
        self.file.write_bytes(b"not JSON")
        with patch.object(Path, "open", side_effect=AssertionError("unexpected content read")):
            result = audit(self.root)
        self.assertIsNone(result["images"])
        self.assertEqual(result["logical_bytes"], 8)

    def test_only_known_directories_are_counted(self):
        (self.root / "unrelated.txt").write_bytes(b"outside")
        (self.folder / "nested").mkdir()
        (self.folder / "nested" / "x").write_bytes(b"abc")
        self.assertEqual(audit(self.root)["logical_bytes"], 3)

    def test_images_ignore_attachments_and_other_formats(self):
        (self.folder / "compressed.zst").write_bytes(b"\xff")
        (self.root / "attachments").mkdir()
        (self.root / "attachments" / "example.jsonl").write_bytes(b"not a session")
        result = audit(self.root, images=True)
        self.assertEqual(result["images"]["records"], 0)
        self.assertTrue(result["complete"])

    def test_hard_links_count_twice_logically_but_have_one_file_identity(self):
        self.file.write_bytes(b"test")
        os.link(self.file, self.folder / "second.jsonl")
        result = audit(self.root, images=True)
        self.assertEqual(result["logical_bytes"], 8)
        self.assertEqual(result["unique_file_bytes"], 4)
        self.assertEqual(result["skipped"], {"unread_session": 2})

    def test_link_shared_with_attachment_cannot_hide_a_skipped_session(self):
        attachments = self.root / "attachments"
        attachments.mkdir()
        self.file.write_bytes(b"{}")
        os.link(self.file, attachments / "copy")
        result = audit(self.root, images=True)
        self.assertEqual(result["skipped"], {"unread_session": 1})
        self.assertFalse(result["complete"])
        self.assertEqual(result["images"]["records"], 0)
        self.assertEqual(result["unique_file_bytes"], 2)

    def test_link_and_reparse_flags(self):
        self.assertTrue(is_link(SimpleNamespace(st_mode=stat.S_IFLNK)))
        self.assertTrue(is_link(SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=1024)))
        self.assertFalse(is_link(self.root.stat()))

    def test_linked_bucket_is_never_entered(self):
        (self.root / "attachments").mkdir()
        self.file.write_bytes(b"outside")
        original = Path.lstat

        def stat_with_junction(path):
            if path == self.folder:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=1024)
            return original(path)

        with patch.object(Path, "lstat", stat_with_junction):
            result = audit(self.root)
        self.assertEqual(result["logical_bytes"], 0)
        self.assertEqual(result["skipped"], {"links_or_special": 1})

    def test_limits_are_global_and_inclusive(self):
        self.file.write_bytes(b"ab")
        archive = self.root / "archived_sessions"
        archive.mkdir()
        (archive / "b").write_bytes(b"c")
        self.assertEqual(audit(self.root, max_entries=2, max_bytes=3)["logical_bytes"], 3)
        for opts in ({"max_entries": 1}, {"max_bytes": 2}):
            with self.subTest(opts=opts), self.assertRaises(ScanLimitExceeded):
                audit(self.root, **opts)

    def test_invalid_records_count_towards_limit(self):
        self.file.write_bytes(b"\ninvalid\n[]\n{}\n")
        result = audit(self.root, images=True, max_records=3)
        self.assertEqual(result["skipped"]["invalid_record"], 2)
        self.assertFalse(result["complete"])
        with self.assertRaisesRegex(ScanLimitExceeded, "record_limit"):
            audit(self.root, images=True, max_records=2)

    def test_oversized_line_stops_inspection(self):
        self.file.write_bytes(b" " * (1 + MAX_LINE_BYTES))
        with self.assertRaises(ScanLimitExceeded):
            audit(self.root, images=True)

    def test_bad_limits_and_unrecognized_roots_are_rejected(self):
        for n in (False, 0, -1):
            with self.assertRaises(ValueError):
                audit(self.root, max_records=n)
        with self.assertRaises(ValueError):
            audit(self.folder)

    def test_no_paths_payloads_or_hashes_in_output(self):
        self.file.write_bytes(b'{"text":"secret-sample","value":"data:image/png;base64,QQ=="}\n')
        before = self.file.read_bytes(), self.file.stat().st_mtime_ns
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(main([str(self.root), "--images"]), 0)
        text = buf.getvalue()
        for value in (self.root.name, self.file.name, "secret-sample", "QQ=="):
            self.assertNotIn(value, text)
        self.assertNotRegex(text, r"\b[a-f0-9]{64}\b")
        self.assertEqual(before, (self.file.read_bytes(), self.file.stat().st_mtime_ns))

    def test_partial_and_fatal_exit_codes(self):
        self.file.write_bytes(b"bad")
        for flags, code in [(["--images"], 1), (["--max-bytes", "2"], 2)]:
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(main([str(self.root), *flags]), code)
            self.assertNotIn(self.root.name, buf.getvalue())
            self.assertIn("skipped" if code == 1 else "error", json.loads(buf.getvalue()))
