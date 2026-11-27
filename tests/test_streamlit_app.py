"""Check the Simi chat flow, history, failure states and rerun safety."""

import json
import unittest
from unittest.mock import patch

from pydantic import create_model
from streamlit.testing.v1 import AppTest

import streamlit_app as ui


def render_app():
    import streamlit_app

    streamlit_app.main()


def hit(number, text, **payload):
    return {
        "id": number,
        "version": 0,
        "score": 0.9,
        "payload": {"text": text, "source": f"/data/guide-{number}.pdf", **payload},
    }


ANSWER = {
    "answer": "Use the portal to delay the order. [1]",
    "sources": ["/data/guide-1.pdf", "/data/guide-2.pdf"],
    "num_contexts": 2,
    "hits": [hit(1, "Cited evidence", page_label="3"), hit(2, "Uncited evidence")],
    "search_question": "How can someone delay their next order?",
}


def completed(output=ANSWER):
    return {"status": "Completed", "output": json.dumps(output)}


def texts(app):
    return [item.value for item in app.text]


def captions(app):
    return [item.value for item in app.caption]


class SimiChatTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(
            "os.environ", {"RAG_PRIMARY_DOCUMENT_SHA256": "", "RAG_CORPUS_LABEL": ""}
        )
        environment.start()
        self.addCleanup(environment.stop)

    def ask(self, app, question):
        app.chat_input[0].set_value(question).run()
        self.assertFalse(app.exception)
        return app

    def test_welcome_shows_simi_suggestions_and_no_upload(self):
        with patch.dict("os.environ", {"RAG_CORPUS_LABEL": "FICTIONAL demo v1"}):
            app = AppTest.from_function(render_app).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.title[0].value, "Hi, I'm Simi")
        self.assertEqual(len(app.get("file_uploader")), 0)
        self.assertEqual(len(app.pills[0].options), 3)
        self.assertIn("FICTIONAL demo v1", texts(app))
        self.assertTrue(any("Never enter patient" in c for c in captions(app)))
        self.assertEqual(app.button(key="new_chat").label, "New chat")

    def test_answer_shows_note_and_cited_sources_without_resending_on_rerun(self):
        with (
            patch("streamlit_app.send_event", return_value="answer-1") as send,
            patch("streamlit_app.fetch_run", return_value=completed()) as fetch,
        ):
            app = self.ask(AppTest.from_function(render_app).run(), "  Delay?  ")
            send.assert_called_once_with(
                "rag/answer_documents",
                {"question": "Delay?", "top_k": 5, "history": []},
            )
            self.assertIn(ANSWER["answer"], texts(app))
            self.assertIn(ui.NO_ACTION_NOTE, captions(app))
            self.assertTrue(any("Searched for" in c for c in captions(app)))
            self.assertIn("Sources · 1 cited", [e.label for e in app.expander])
            self.assertIn("Cited evidence", texts(app))
            self.assertNotIn("Uncited evidence", texts(app))
            app.toggle[0].set_value(True).run()
            self.assertIn("Uncited evidence", texts(app))
            app.run()
            send.assert_called_once()
            fetch.assert_called_once_with("answer-1")
        self.assertIsNone(ui_active(app)["pending"])

    def test_follow_up_sends_answered_history_and_primary_passage_limit(self):
        with (
            patch.dict("os.environ", {"RAG_PRIMARY_DOCUMENT_SHA256": "a" * 64}),
            patch("streamlit_app.send_event", side_effect=["a-1", "a-2"]) as send,
            patch("streamlit_app.fetch_run", return_value=completed()),
        ):
            app = self.ask(AppTest.from_function(render_app).run(), "First?")
            self.ask(app, "And for six months?")
        data = send.call_args.args[1]
        self.assertEqual(data["top_k"], 20)
        self.assertEqual(
            data["history"],
            [
                {"role": "advisor", "text": "First?"},
                {"role": "simi", "text": ANSWER["answer"]},
            ],
        )

    def test_suggestion_starts_the_chat(self):
        label = next(iter(ui.SUGGESTIONS))
        with (
            patch("streamlit_app.send_event", return_value="s-1") as send,
            patch("streamlit_app.fetch_run", return_value=completed()),
        ):
            app = AppTest.from_function(render_app).run()
            app.pills[0].set_value(label).run()
        self.assertFalse(app.exception)
        self.assertEqual(send.call_args.args[1]["question"], ui.SUGGESTIONS[label])
        self.assertEqual(len(app.title), 0)

    def test_new_chat_keeps_previous_chat_in_sidebar(self):
        with (
            patch("streamlit_app.send_event", return_value="c-1"),
            patch("streamlit_app.fetch_run", return_value=completed()),
        ):
            app = self.ask(AppTest.from_function(render_app).run(), "Old chat?")
            first = app.session_state["active_chat"]
            app.button(key="new_chat").click().run()
            self.assertEqual(app.title[0].value, "Hi, I'm Simi")
            self.assertNotIn(ANSWER["answer"], texts(app))
            app.button(key="new_chat").click().run()
            self.assertEqual(len(app.session_state["chats"]), 2)
            app.button(key=f"open_{first}").click().run()
        self.assertFalse(app.exception)
        self.assertIn(ANSWER["answer"], texts(app))
        self.assertEqual(app.session_state["active_chat"], first)

    def test_send_failure_shows_in_that_turn_and_ask_again_resends(self):
        with patch("streamlit_app.send_event", side_effect=RuntimeError("offline")):
            app = self.ask(AppTest.from_function(render_app).run(), "Delay?")
        self.assertIn("couldn't send", app.error[0].value)
        self.assertNotIn(ANSWER["answer"], texts(app))
        with (
            patch("streamlit_app.send_event", return_value="retry-1") as send,
            patch("streamlit_app.fetch_run", return_value=completed()),
        ):
            chat_id = app.session_state["active_chat"]
            app.button(key=f"retry_{chat_id}").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(send.call_args.args[1]["question"], "Delay?")
        self.assertIn(ANSWER["answer"], texts(app))
        self.assertEqual(len(app.error), 0)

    def test_failed_run_is_never_sent_as_history(self):
        with (
            patch("streamlit_app.send_event", side_effect=["f-1", "f-2"]) as send,
            patch("streamlit_app.fetch_run", return_value={"status": "Failed"}),
        ):
            app = self.ask(AppTest.from_function(render_app).run(), "First?")
            self.assertIn("couldn't finish", app.error[0].value)
            self.ask(app, "Second?")
        self.assertEqual(send.call_args.args[1]["history"], [])

    def test_paused_run_disables_input_and_check_again_uses_same_event(self):
        with (
            patch("streamlit_app.send_event", return_value="p-1") as send,
            patch(
                "streamlit_app.fetch_run", side_effect=RuntimeError("Server offline")
            ),
        ):
            app = self.ask(AppTest.from_function(render_app).run(), "Delay?")
        self.assertIn("Server offline", app.warning[0].value)
        self.assertTrue(app.chat_input[0].proto.disabled)
        with patch("streamlit_app.fetch_run", return_value=completed()) as fetch:
            chat_id = app.session_state["active_chat"]
            app.button(key=f"check_{chat_id}").click().run()
            fetch.assert_called_once_with("p-1")
        send.assert_called_once()
        self.assertFalse(app.exception)
        self.assertIn(ANSWER["answer"], texts(app))
        self.assertFalse(app.chat_input[0].proto.disabled)

    def test_completed_run_without_output_pauses_with_clear_message(self):
        with (
            patch("streamlit_app.send_event", return_value="n-1"),
            patch("streamlit_app.fetch_run", return_value={"status": "Completed"}),
        ):
            app = self.ask(AppTest.from_function(render_app).run(), "Delay?")
        self.assertEqual(ui_active(app)["pending"]["phase"], "paused")
        self.assertIn("has no result", app.warning[0].value)

    def test_timeout_preserves_event_and_does_not_resubmit(self):
        with (
            patch("streamlit_app.send_event", return_value="t-1") as send,
            patch("streamlit_app.fetch_run", return_value=None),
            patch("streamlit_app.POLL_TIMEOUT_SECONDS", 0),
        ):
            app = self.ask(AppTest.from_function(render_app).run(), "Delay?")
            self.assertIn("Still waiting", app.warning[0].value)
            self.assertEqual(ui_active(app)["pending"]["event_id"], "t-1")
            app.run()
        send.assert_called_once()
        self.assertFalse(app.exception)

    def test_waiting_reply_shows_status_and_blank_input_sends_nothing(self):
        with (
            patch("streamlit_app.send_event", return_value="w-1") as send,
            patch("streamlit_app.fetch_run", return_value={"status": "Running"}),
        ):
            app = self.ask(AppTest.from_function(render_app).run(), "   ")
            send.assert_not_called()
            self.ask(app, "Delay?")
        self.assertIn("Checking the guidance", app.status[0].label)
        self.assertTrue(app.chat_input[0].proto.disabled)

    def test_stale_answer_model_does_not_drop_passages(self):
        legacy_model = create_model(
            "LegacyAnswer",
            answer=(str, ...),
            sources=(list[str], ...),
            num_contexts=(int, ...),
        )
        with (
            patch("streamlit_app.RAGQueryResult", legacy_model),
            patch("streamlit_app.send_event", return_value="l-1"),
            patch("streamlit_app.fetch_run", return_value=completed()),
        ):
            app = self.ask(AppTest.from_function(render_app).run(), "Delay?")
        message = ui_active(app)["messages"][-1]
        self.assertEqual(message["output"]["hits"], ANSWER["hits"])
        self.assertIn("Cited evidence", texts(app))

    def test_model_and_document_text_is_shown_literally(self):
        self.assertEqual(
            ui.escape_markdown("[x](http://e) :red[y]"),
            r"\[x\]\(http\://e\) \:red\[y\]",
        )


def ui_active(app):
    return app.session_state["chats"][app.session_state["active_chat"]]


if __name__ == "__main__":
    unittest.main()
