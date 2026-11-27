"""Check the admin indexing script without a running Inngest server."""

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from scripts import index_guidance

INDEXED = {
    "status": "indexed",
    "source": "guide.docx",
    "chunks": 3,
    "ingested": 3,
    "indexed": True,
    "collection": "test",
}


class IndexGuidanceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name) / "data"
        (self.data / "guidance").mkdir(parents=True)
        self.guide = self.data / "guidance" / "guide.docx"
        self.guide.write_bytes(b"synthetic")
        patcher = patch("scripts.index_guidance.DATA_DIR", self.data)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_script(self, *paths):
        output = io.StringIO()
        with redirect_stdout(output), patch("scripts.index_guidance.load_dotenv"):
            code = index_guidance.main([str(path) for path in paths])
        return code, output.getvalue()

    def test_indexes_each_file_through_the_ingest_event(self):
        second = self.data / "guidance" / "faq.pdf"
        second.write_bytes(b"synthetic")
        with (
            patch(
                "scripts.index_guidance.send_event", side_effect=["e1", "e2"]
            ) as send,
            patch(
                "scripts.index_guidance.fetch_run",
                return_value={"status": "Completed", "output": INDEXED},
            ),
        ):
            code, output = self.run_script(self.guide, second)
        self.assertEqual(code, 0)
        self.assertEqual(
            [call.args for call in send.call_args_list],
            [
                ("rag/ingest_document", {"path": str(self.guide.resolve())}),
                ("rag/ingest_document", {"path": str(second.resolve())}),
            ],
        )
        self.assertIn("INDEXED", output)
        self.assertIn("3 chunks", output)
        self.assertIn("2 of 2 documents indexed", output)

    def test_failures_no_text_and_bad_paths_exit_nonzero_without_stopping(self):
        outside = Path(tempfile.gettempdir()) / "outside.docx"
        no_text = {**INDEXED, "status": "no_text", "chunks": 0, "ingested": 0}
        with (
            patch(
                "scripts.index_guidance.send_event", side_effect=["e1", "e2"]
            ) as send,
            patch(
                "scripts.index_guidance.fetch_run",
                side_effect=[
                    {"status": "Failed"},
                    {"status": "Completed", "output": no_text},
                ],
            ),
        ):
            code, output = self.run_script(outside, self.guide, self.guide)
        self.assertEqual(code, 1)
        self.assertEqual(send.call_count, 2)
        self.assertIn("data/ folder", output)
        self.assertIn("run failed", output)
        self.assertIn("NO TEXT", output)
        self.assertIn("0 of 3 documents indexed", output)

    def test_wait_retries_status_errors_and_times_out(self):
        runs = iter(
            [RuntimeError("blip"), {"status": "Running"}, {"status": "Completed"}]
        )

        def fetch(_):
            value = next(runs)
            if isinstance(value, Exception):
                raise value
            return value

        with patch("scripts.index_guidance.fetch_run", side_effect=fetch):
            run = index_guidance.wait_for_run("e1", sleep=lambda _: None)
        self.assertEqual(run["status"], "Completed")
        clock = iter([0, 0, 11])
        with (
            patch("scripts.index_guidance.fetch_run", return_value=None),
            self.assertRaises(TimeoutError),
        ):
            index_guidance.wait_for_run(
                "e1", timeout=10, clock=lambda: next(clock), sleep=lambda _: None
            )


if __name__ == "__main__":
    unittest.main()
