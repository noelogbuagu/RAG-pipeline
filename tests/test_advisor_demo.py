"""Verify upload fixtures through the real loader; no model requests."""

import json
import tempfile
import unittest
from pathlib import Path

from data_loader import load_and_chunk_document
from scripts.create_advisor_demo import FIXTURE, create_documents


class AdvisorDemoTests(unittest.TestCase):
    def test_all_fictional_documents_load_and_generation_preserves_existing_files(self):
        fixture = json.loads(FIXTURE.read_text())
        passages = fixture["passages"]
        self.assertEqual(len({p["id"] for p in passages}), len(passages))
        self.assertEqual(len({c["id"] for c in fixture["cases"]}), 6)
        for case in fixture["cases"]:
            self.assertTrue(set(case["passage_ids"]) <= {p["id"] for p in passages})
        with tempfile.TemporaryDirectory() as directory:
            paths = create_documents(Path(directory))
            original = [path.read_bytes() for path in paths]
            for passage, path in zip(passages, paths, strict=True):
                chunks = load_and_chunk_document(path).chunks
                self.assertEqual(len(chunks), 1)
                self.assertIn(passage["text"], chunks[0].text)
                self.assertIn(passage["source"], chunks[0].text)
                self.assertIn("Not business policy", chunks[0].text)
            self.assertEqual(create_documents(Path(directory)), paths)
            self.assertEqual([path.read_bytes() for path in paths], original)
