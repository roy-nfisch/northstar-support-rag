"""Exercise the application inside an isolated, non-root container."""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE_URL = "http://127.0.0.1:8000"


def request(path: str, payload: dict | None = None):
    body = None if payload is None else json.dumps(payload).encode()
    headers = {} if body is None else {"Content-Type": "application/json"}
    response = urllib.request.urlopen(
        urllib.request.Request(BASE_URL + path, data=body, headers=headers),
        timeout=30,
    )
    with response:
        return json.load(response)


def wait_for_readiness(server: subprocess.Popen) -> None:
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError("The application exited before becoming ready")
        try:
            assert request("/health")["status"] == "ready"
            return
        except (OSError, urllib.error.URLError):
            time.sleep(0.25)
    raise RuntimeError("The application did not become ready")


def main() -> None:
    assert os.getuid() != 0, "The application image must use a non-root user"
    subprocess.run(
        [sys.executable, "-m", "northstar_rag", "rebuild"],
        check=True,
        timeout=120,
    )
    server = subprocess.Popen(
        [sys.executable, "-m", "northstar_rag", "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for_readiness(server)
        index = request("/index")
        assert (index["document_count"], index["chunk_count"]) == (10, 22)
        question = (
            "Which payment details must I include "
            "when reporting a duplicate charge?"
        )
        answer = request("/questions/ask", {"question": question})
        assert answer["question"] == question
        assert answer["status"] == "answered"
        assert "billing-refunds" in answer["citations"]
        assert "payment references" in answer["answer"]
        selected = request("/questions/random?set=calibration")
        assert set(selected) == {"id", "question"}
        assert selected["id"] and selected["question"]
        random_answer = request(
            "/questions/ask", {"question": selected["question"]}
        )
        assert random_answer["status"] in {"answered", "abstained"}
        cases = request("/evaluation/cases?set=supplemental")
        assert cases["case_set"] == "supplemental"
        assert len(cases["cases"]) == 2
        with urllib.request.urlopen(BASE_URL, timeout=5) as response:
            assert b"<html" in response.read().lower()
        print("Non-root offline application HTTP smoke passed")
    finally:
        server.terminate()
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


if __name__ == "__main__":
    main()
