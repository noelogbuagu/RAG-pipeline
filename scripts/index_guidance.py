"""Index advisor guidance through the running ingest workflow, one file at a time.

Run from the project root with the backend and Inngest started:

    uv run python -m scripts.index_guidance data/guidance/*.docx data/guidance/*.pdf
"""

import argparse
import sys
import time
from collections.abc import Callable
from pathlib import Path

from dotenv import load_dotenv

from custom_types import RAGIngestResult
from workflow_client import fetch_run, run_output, send_event

PROJECT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_DIR / "data"
RUN_TIMEOUT_SECONDS = 600
POLL_SECONDS = 2
FINISHED = {"Completed", "Failed", "Cancelled"}


def wait_for_run(
    event_id: str,
    timeout: float = RUN_TIMEOUT_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """Poll until the run finishes; brief status-read failures are retried."""
    deadline = clock() + timeout
    while True:
        try:
            run = fetch_run(event_id)
        except RuntimeError:
            run = None
        if run and run.get("status") in FINISHED:
            return run
        if clock() >= deadline:
            raise TimeoutError(
                f"still running after {timeout:.0f}s; check event {event_id} in Inngest"
            )
        sleep(POLL_SECONDS)


def index_document(path: Path) -> RAGIngestResult:
    """Submit one document and report only a fully stored result."""
    resolved = path.expanduser().resolve()
    if not resolved.is_relative_to(DATA_DIR.resolve()):
        raise ValueError("move the file under the project's data/ folder first")
    if resolved.suffix.lower() not in {".pdf", ".docx"} or not resolved.is_file():
        raise ValueError("expected an existing .pdf or .docx file")
    event_id = send_event("rag/ingest_document", {"path": str(resolved)})
    run = wait_for_run(event_id)
    if run["status"] != "Completed":
        raise RuntimeError(
            f"run {run['status'].lower()}; inspect event {event_id} in Inngest"
        )
    return RAGIngestResult.model_validate(run_output(run))


def index_documents(paths: list[Path]) -> int:
    """Index files in order and return how many did not produce searchable text."""
    problems = 0
    for path in paths:
        try:
            result = index_document(path)
        except Exception as exc:
            print(f"FAILED   {path}: {exc}")
            problems += 1
            continue
        if result.status == "no_text":
            print(f"NO TEXT  {path}: nothing extractable (scanned files need OCR)")
            problems += 1
        else:
            print(f"INDEXED  {path}: {result.ingested} chunks")
    print(f"{len(paths) - problems} of {len(paths)} documents indexed.")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", type=Path, help="PDF or DOCX files")
    arguments = parser.parse_args(argv)
    load_dotenv(PROJECT_DIR / ".env")
    return 1 if index_documents(arguments.paths) else 0


if __name__ == "__main__":
    sys.exit(main())
