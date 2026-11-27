"""Check Inngest event submission and run reading, shared by the UI and scripts."""

import io
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import URLError

import workflow_client as client


class WorkflowClientTests(unittest.TestCase):
    def test_event_run_summary_is_resolved_to_authoritative_run_details(self):
        summary = {"run_id": "run/123", "status": "Completed", "ended_at": None}
        detail = {"run_id": "run/123", "status": "Running", "ended_at": None}
        with patch(
            "workflow_client.urlopen",
            side_effect=[
                io.BytesIO(json.dumps({"data": [summary]}).encode()),
                io.BytesIO(json.dumps({"data": detail}).encode()),
            ],
        ) as http:
            self.assertEqual(client.fetch_run("event-123"), detail)
            self.assertTrue(http.call_args.args[0].endswith("/v1/runs/run%2F123"))

    def test_run_details_return_output_and_reject_unavailable_or_invalid_data(self):
        summary = {"run_id": "run-123", "status": "Completed"}
        completed = {"run_id": "run-123", "status": "Completed", "output": {"hits": []}}
        for response, error in [
            ({"data": completed}, None),
            ({"data": {"run_id": "other"}}, ValueError),
            ({"data": []}, ValueError),
            (URLError("offline"), RuntimeError),
        ]:
            with (
                self.subTest(response=response),
                patch(
                    "workflow_client.urlopen",
                    side_effect=[
                        io.BytesIO(json.dumps({"data": [summary]}).encode()),
                        response
                        if isinstance(response, Exception)
                        else io.BytesIO(json.dumps(response).encode()),
                    ],
                ),
            ):
                if error:
                    with self.assertRaises(error):
                        client.fetch_run("event")
                else:
                    self.assertEqual(client.fetch_run("event"), completed)

    def test_send_uses_synchronous_client_and_returns_event_id(self):
        inngest_client = Mock()
        inngest_client.send_sync.return_value = ["event-123"]
        with patch("workflow_client.get_inngest_client", return_value=inngest_client):
            self.assertEqual(
                client.send_event("rag/ingest_document", {"path": "/data/test.pdf"}),
                "event-123",
            )
            event = inngest_client.send_sync.call_args.args[0]
            self.assertEqual(event.name, "rag/ingest_document")
            self.assertEqual(event.data, {"path": "/data/test.pdf"})
            inngest_client.send_sync.return_value = []
            with self.assertRaises(RuntimeError):
                client.send_event("rag/query_documents", {"question": "test"})

    def test_fetch_run_timeout_url_encoding_and_response_validation(self):
        for data, expected in [
            ([], None),
            ([{"status": "Running"}], {"status": "Running"}),
        ]:
            with patch(
                "workflow_client.urlopen",
                return_value=io.BytesIO(json.dumps({"data": data}).encode()),
            ) as http:
                self.assertEqual(client.fetch_run("a/b"), expected)
                self.assertTrue(
                    http.call_args.args[0].endswith("/v1/events/a%2Fb/runs")
                )
                self.assertEqual(http.call_args.kwargs["timeout"], 5)
        for body in [{}, {"data": [1]}, {"data": [{}, {}]}]:
            with patch(
                "workflow_client.urlopen",
                return_value=io.BytesIO(json.dumps(body).encode()),
            ):
                with self.assertRaises(ValueError):
                    client.fetch_run("event-123")
        with patch("workflow_client.urlopen", side_effect=URLError("offline")):
            with self.assertRaisesRegex(RuntimeError, "Check that Inngest"):
                client.fetch_run("event-123")

    def test_run_output_decodes_strings_and_rejects_missing_output(self):
        self.assertEqual(client.run_output({"output": '{"a": 1}'}), {"a": 1})
        self.assertEqual(client.run_output({"output": {"a": 1}}), {"a": 1})
        with self.assertRaisesRegex(RuntimeError, "has no result"):
            client.run_output({"status": "Completed"})


if __name__ == "__main__":
    unittest.main()
