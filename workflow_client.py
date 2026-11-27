"""Submit Inngest events and read their runs; shared by the UI and admin scripts."""

import json
import os
from functools import lru_cache
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import urlopen

import inngest


def dev_server_url() -> str:
    """Use one dev-server address for both sending events and reading results."""
    return os.getenv("INNGEST_DEV_SERVER_URL", "http://127.0.0.1:8288").rstrip("/")


@lru_cache(maxsize=1)
def get_inngest_client() -> inngest.Inngest:
    """Reuse one synchronous development client per process."""
    return inngest.Inngest(
        app_id="rag_app",
        is_production=False,
        event_api_base_url=dev_server_url(),
        request_timeout=10,
    )


def send_event(name: str, data: dict[str, object]) -> str:
    """Submit one workflow and return its event ID, not a completion claim."""
    event_ids = get_inngest_client().send_sync(inngest.Event(name=name, data=data))
    if len(event_ids) != 1:
        raise RuntimeError("Inngest did not return exactly one event ID.")
    return event_ids[0]


def fetch_run(event_id: str) -> dict | None:
    """Read the single run triggered by one of our events, with a bounded request."""
    url = f"{dev_server_url()}/v1/events/{quote(event_id, safe='')}/runs"
    try:
        with urlopen(url, timeout=5) as response:
            body = json.load(response)
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise RuntimeError(
            "Could not read run status. Check that Inngest is running."
        ) from exc
    runs = body.get("data") if isinstance(body, dict) else None
    if not isinstance(runs, list) or len(runs) > 1:
        raise ValueError("Expected at most one Inngest run for this event.")
    if not runs:
        return None
    if not isinstance(runs[0], dict):
        raise ValueError("Inngest returned an invalid run.")
    run = runs[0]
    # Local event summaries can say Completed before a run ends and omit output.
    run_id = run.get("run_id")
    if "output" not in run and isinstance(run_id, str) and run_id:
        try:
            with urlopen(
                f"{dev_server_url()}/v1/runs/{quote(run_id, safe='')}", timeout=5
            ) as response:
                detail = json.load(response)
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise RuntimeError(
                "Could not read run details. Check that Inngest is running."
            ) from exc
        run = detail.get("data") if isinstance(detail, dict) else None
        if not isinstance(run, dict) or run.get("run_id") != run_id:
            raise ValueError("Inngest returned invalid run details.")
    return run


def run_output(run: dict) -> object:
    """Return a completed run's output, decoding the JSON string form if needed."""
    output = run.get("output")
    if output is None:
        raise RuntimeError(
            "The run reports completion but has no result. Check its output in Inngest."
        )
    return json.loads(output) if isinstance(output, str) else output
