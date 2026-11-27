"""Simi: an advisor chat over pre-indexed guidance; FastAPI owns the Qdrant connection."""

import os
import re
import time
import uuid
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv

from custom_types import ChatTurn, RAGAnswerRequest, RAGQueryResult, RAGSearchResult
from workflow_client import dev_server_url, fetch_run, run_output, send_event

PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env")
POLL_TIMEOUT_SECONDS = 120
HISTORY_TURNS = 6
TITLE_CHARACTERS = 48
LOGO_BASE = "https://cdn.prod.website-files.com/6201fc98dd25fefcb19294c6/"
SIDEBAR_LOGO = LOGO_BASE + "625e248d8c33c00b225d3995_Style%3DAlternate%202.svg"
HEADER_LOGO = LOGO_BASE + "625e158b30a70f7f1caafbe8_Style%3DMain.svg"
SIMI_AVATAR = ":material/support_agent:"
ADVISOR_AVATAR = ":material/person:"
NO_ACTION_NOTE = (
    "Simi has not checked or changed an account or approved a refund. "
    "Individual eligibility requires an authorised account check against the applicable criteria."
)
SUGGESTIONS = {
    ":material/event_repeat: Delay a next order": (
        "How can someone delay their next order, and what happens to later dates?"
    ),
    ":material/cancel: Cancellation conditions": (
        "What conditions apply when someone wants to cancel?"
    ),
    ":material/help: What needs clarifying?": (
        "Which parts of the cancellation guidance are unclear or need clarification?"
    ),
}


def escape_markdown(text: str) -> str:
    """Show model or document text literally where Streamlit parses Markdown."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|<>~:$])", r"\\\1", text)


def primary_digest() -> str:
    return os.getenv("RAG_PRIMARY_DOCUMENT_SHA256", "").strip().lower()


def passage_limit() -> int:
    """Wider retrieval helps compare a primary source with the rest of the corpus."""
    return 20 if primary_digest() else 5


def new_chat_record() -> dict:
    return {"title": None, "messages": [], "pending": None}


def init_state() -> None:
    """Keep every chat for this browser session only; nothing is stored elsewhere."""
    if "chats" not in st.session_state:
        chat_id = uuid.uuid4().hex
        st.session_state["chats"] = {chat_id: new_chat_record()}
        st.session_state["active_chat"] = chat_id


def active_chat() -> dict:
    return st.session_state["chats"][st.session_state["active_chat"]]


def start_new_chat() -> None:
    """Open an empty chat, reusing the current one if nothing has been asked yet."""
    if not active_chat()["messages"]:
        return
    chat_id = uuid.uuid4().hex
    st.session_state["chats"][chat_id] = new_chat_record()
    st.session_state["active_chat"] = chat_id


def open_chat(chat_id: str) -> None:
    st.session_state["active_chat"] = chat_id


def recent_history(messages: list[dict]) -> list[ChatTurn]:
    """Answered exchanges only: a failed reply never shapes the next search."""
    turns: list[ChatTurn] = []
    for question, reply in zip(messages, messages[1:]):
        if question["role"] == "advisor" and reply.get("status") == "answered":
            answer = str(reply["output"].get("answer", "")).strip()
            if answer:
                turns += [
                    ChatTurn(role="advisor", text=question["text"]),
                    ChatTurn(role="simi", text=answer[:4000]),
                ]
    return turns[-HISTORY_TURNS:]


def request_answer(chat: dict) -> None:
    """Send the chat's latest advisor message; record a failed reply if sending fails."""
    question = chat["messages"][-1]["text"]
    try:
        request = RAGAnswerRequest(
            question=question,
            top_k=passage_limit(),
            history=recent_history(chat["messages"][:-1]),
        )
        event_id = send_event("rag/answer_documents", request.model_dump())
    except Exception:
        chat["messages"].append(
            {
                "role": "simi",
                "status": "failed",
                "error": "Simi couldn't send this question. Check that the guidance "
                "service and Inngest are running, then ask again.",
            }
        )
        return
    chat["pending"] = {
        "event_id": event_id,
        "question": question,
        "phase": "waiting",
        "started": time.monotonic(),
    }


def ask(question: str) -> None:
    chat = active_chat()
    chat["messages"].append({"role": "advisor", "text": question})
    if chat["title"] is None:
        chat["title"] = question[:TITLE_CHARACTERS] + (
            "…" if len(question) > TITLE_CHARACTERS else ""
        )
    request_answer(chat)


def ask_again() -> None:
    """Resend the advisor's last question as a new run after a failed reply."""
    chat = active_chat()
    chat["messages"].pop()
    request_answer(chat)


def render_passage(number: int, hit) -> None:
    payload = hit.payload or {}
    label = f"[{number}] {Path(str(payload.get('source', 'Unknown source'))).name}"
    if payload.get("page_label") is not None:
        label += f" · page {payload['page_label']}"
    if primary_digest() and payload.get("document_sha256") == primary_digest():
        label += " · primary source"
    st.markdown(f"**{escape_markdown(label)}**")
    # Treat document contents as text, not executable HTML or Markdown.
    st.text(str(payload.get("text", "")))


def render_answer(message: dict, question: str, key: str) -> None:
    output = message["output"]
    RAGQueryResult.model_validate({**output, "hits": output.get("hits", [])})
    # Read the stored wire payload: a hot-reloaded older model could drop new fields.
    hits = RAGSearchResult.model_validate({"hits": output.get("hits", [])}).hits
    answer_text = str(output["answer"])
    st.text(answer_text)
    searched = str(output.get("search_question") or "").strip()
    if searched and searched.casefold() != question.strip().casefold():
        st.caption(f":material/search: Searched for: {escape_markdown(searched)}")
    st.caption(NO_ACTION_NOTE)
    if not hits:
        return
    cited = sorted(
        {
            int(number)
            for number in re.findall(r"\[(\d+)\]", answer_text)
            if 1 <= int(number) <= len(hits)
        }
    )
    with st.expander(
        f"Sources · {len(cited)} cited", icon=":material/menu_book:", type="compact"
    ):
        for number in cited:
            render_passage(number, hits[number - 1])
        uncited = [n for n in range(1, len(hits) + 1) if n not in cited]
        if uncited and st.toggle(
            f"Show {len(uncited)} retrieved passages Simi did not cite",
            key=f"uncited_{key}",
        ):
            for number in uncited:
                render_passage(number, hits[number - 1])
        st.caption(
            "Retrieval ranks passages by similarity; a citation does not prove the "
            "passage fully supports the claim."
        )


def render_messages(chat_id: str, chat: dict) -> None:
    messages = chat["messages"]
    for index, message in enumerate(messages):
        if message["role"] == "advisor":
            with st.chat_message("user", avatar=ADVISOR_AVATAR):
                st.text(message["text"])
            continue
        question = messages[index - 1]["text"] if index else ""
        with st.chat_message("assistant", avatar=SIMI_AVATAR):
            if message["status"] == "answered":
                render_answer(message, question, f"{chat_id}_{index}")
            else:
                st.error(message["error"], icon=":material/error:")
                if index == len(messages) - 1 and chat["pending"] is None:
                    st.button(
                        "Ask again",
                        key=f"retry_{chat_id}",
                        icon=":material/refresh:",
                        on_click=ask_again,
                    )


def poll_pending(chat_id: str) -> None:
    """Poll without a blocking sleep loop; pausing never cancels or resends a job."""
    chat = st.session_state["chats"][chat_id]
    job = chat["pending"]
    if job is None:
        return
    if job["phase"] == "waiting":
        try:
            if time.monotonic() - job["started"] >= POLL_TIMEOUT_SECONDS:
                raise TimeoutError(
                    "Still waiting after two minutes. The answer may still be on its way."
                )
            run = fetch_run(job["event_id"])
            status = run.get("status") if run else None
            if status == "Completed":
                output = run_output(run)
                if not isinstance(output, dict):
                    raise ValueError("The answer run returned an unexpected result.")
                RAGQueryResult.model_validate(
                    {**output, "hits": output.get("hits", [])}
                )
                # Keep the wire payload, not a re-dumped model (see render_answer).
                chat["messages"].append(
                    {"role": "simi", "status": "answered", "output": output}
                )
                chat["pending"] = None
            elif status in {"Failed", "Cancelled"}:
                chat["messages"].append(
                    {
                        "role": "simi",
                        "status": "failed",
                        "error": "Simi couldn't finish this answer. Ask again, or "
                        f"inspect the run in Inngest ({dev_server_url()}).",
                    }
                )
                chat["pending"] = None
        except (RuntimeError, ValueError, TimeoutError) as exc:
            job.update(phase="paused", error=str(exc))
        if job["phase"] != "waiting" or chat["pending"] is None:
            # Rebuild the page without a timer once polling is no longer needed.
            st.rerun()
    with st.chat_message("assistant", avatar=SIMI_AVATAR):
        if job["phase"] == "paused":
            st.warning(job["error"], icon=":material/hourglass_disabled:")
            if st.button(
                "Check again", key=f"check_{chat_id}", icon=":material/refresh:"
            ):
                job.update(phase="waiting", started=time.monotonic())
                st.rerun()
        else:
            st.status(":shimmer[Checking the guidance]", type="compact")


def render_sidebar() -> None:
    chats = st.session_state["chats"]
    with st.sidebar:
        st.button(
            "New chat",
            key="new_chat",
            type="primary",
            icon=":material/add:",
            width="stretch",
            on_click=start_new_chat,
        )
        started = [(cid, chat) for cid, chat in chats.items() if chat["messages"]]
        if started:
            st.caption("This session")
        for chat_id, chat in reversed(started):
            st.button(
                escape_markdown(chat["title"] or "Untitled chat"),
                key=f"open_{chat_id}",
                type="secondary"
                if chat_id == st.session_state["active_chat"]
                else "tertiary",
                icon=":material/hourglass_top:"
                if chat["pending"]
                else ":material/chat_bubble:",
                width="stretch",
                on_click=open_chat,
                args=(chat_id,),
            )
        st.space("medium")
        with st.expander("About this guidance", icon=":material/info:"):
            st.text(
                os.getenv("RAG_CORPUS_LABEL")
                or "Unlabelled guidance set. Ask the guidance owner which documents are loaded."
            )
            if primary_digest():
                st.caption(
                    "A primary document is configured. Simi leads with its passages and "
                    "flags unresolved differences; primary status does not make draft terms final."
                )
            st.caption(
                "Chats last for this browser session only. Answers can miss evidence: "
                "check the cited sources before acting on anything consequential."
            )
        st.caption(
            "General process guidance only. Simi cannot see or change accounts. "
            "Never enter patient names, contact details or other identifying information."
        )


def main() -> None:
    """Build the chat without importing main.py or opening Qdrant storage."""
    st.set_page_config(
        page_title="Simi · SimpleOnline Healthcare",
        page_icon=":material/support_agent:",
        layout="centered",
    )
    st.logo(
        SIDEBAR_LOGO,
        icon_image=HEADER_LOGO,
        link="https://www.simpleonlinehealthcare.com",
        size="large",
    )
    init_state()
    render_sidebar()
    chat_id = st.session_state["active_chat"]
    chat = active_chat()

    prompt = st.chat_input(
        "Ask Simi a process question (no patient details)",
        key=f"chat_input_{chat_id}",
        max_chars=2000,
        disabled=chat["pending"] is not None,
    )
    if not chat["messages"]:
        st.title("Hi, I'm Simi")
        st.markdown(
            "I answer process questions from the approved advisor guidance and show "
            "the sources I used. I can't see or change customer accounts."
        )
        suggestions = st.empty()
        selected = suggestions.pills(
            "Suggested questions",
            list(SUGGESTIONS),
            key=f"suggestions_{chat_id}",
            label_visibility="collapsed",
        )
        if selected and not prompt:
            prompt = SUGGESTIONS[selected]
        if prompt:
            suggestions.empty()
    if prompt and prompt.strip() and chat["pending"] is None:
        ask(prompt.strip())
        # Redraw with the input disabled and the pending reply visible.
        st.rerun()

    render_messages(chat_id, chat)
    job = chat["pending"]
    interval = 2 if job and job["phase"] == "waiting" else None
    st.fragment(poll_pending, run_every=interval, key=f"poll_{chat_id}")(chat_id)


if __name__ == "__main__":
    main()
