"""Exercise the installed OpenDocKit wheel through a real Gateway HTTP server."""

import os
import re
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

HOST_BACKEND = Path(__file__).resolve().parents[2] / "host" / "backend"
GOOD_RTF = rb"{\rtf1\ansi OpenDocKit Gateway smoke test\par}"
BAD_HWP = bytes.fromhex("D0CF11E0A1B11AE1") + b"\x00\x01garbage" * 50

# Reuse the pinned host's no-network model and ephemeral configuration, not
# the developer's regular Gateway, credentials, database, or workspace.
START_GATEWAY = r"""
import os
import sys
from pathlib import Path

import uvicorn
from _replay_fixture import REPLAY_MODEL_BLOCK, build_config_yaml, prepare_hermetic_extras

home = Path(sys.argv[1])
config = home / "config.yaml"
config.write_text(
    build_config_yaml(model_block=REPLAY_MODEL_BLOCK, home=home)
    + f"\nuploads:\n  auto_convert_documents: {sys.argv[2]}\n"
    + "\nplugins:\n  - use: deerflow_extension_opendockit:install\n    required: true\n",
    encoding="utf-8",
)
os.environ["DEER_FLOW_HOME"] = str(home)
os.environ["DEER_FLOW_CONFIG_PATH"] = str(config)
os.environ["DEER_FLOW_EXTENSIONS_CONFIG_PATH"] = str(prepare_hermetic_extras(home))
uvicorn.run("app.gateway.app:app", host="127.0.0.1", port=0, log_level="info")
"""


@pytest.fixture(params=[False, True], ids=["conversion-off", "conversion-on"])
def gateway(tmp_path, request):
    if not (HOST_BACKEND / "app" / "gateway" / "app.py").is_file():
        pytest.fail("Expected the DeerFlow checkout at ../host, as in extension CI")

    enabled = request.param
    env = {
        "PATH": os.defpath,
        "HOME": str(tmp_path),
        "PYTHONPATH": os.pathsep.join([str(HOST_BACKEND), str(HOST_BACKEND / "tests")]),
        "AUTH_JWT_SECRET": "isolated-opendockit-http-test-only",
    }
    log = tmp_path / "gateway.log"
    with log.open("w", encoding="utf-8") as output:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                START_GATEWAY,
                str(tmp_path),
                str(enabled).lower(),
            ],
            cwd=HOST_BACKEND,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline and proc.poll() is None:
            match = re.search(
                r"Uvicorn running on (http://127\.0\.0\.1:\d+)",
                log.read_text(encoding="utf-8", errors="replace"),
            )
            if match:
                with httpx.Client(
                    base_url=match[1], timeout=20, trust_env=False
                ) as client:
                    yield client, enabled
                return
            time.sleep(0.1)
        pytest.fail(
            "Gateway did not start:\n"
            + log.read_text(encoding="utf-8", errors="replace")[-12000:]
        )
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def test_upload_over_http(gateway):
    client, enabled = gateway
    registration = client.post(
        "/api/v1/auth/register",
        json={"email": "opendockit@example.com", "password": "gateway-test-only-123"},
    )
    assert registration.status_code == 201, registration.text
    csrf = client.cookies.get("csrf_token")
    assert csrf
    headers = {"X-CSRF-Token": csrf}
    thread_id = str(uuid4())
    thread = client.post(
        "/api/threads", json={"thread_id": thread_id, "metadata": {}}, headers=headers
    )
    assert thread.status_code == 200, thread.text

    uploaded = client.post(
        f"/api/threads/{thread_id}/uploads",
        headers=headers,
        files=[
            ("files", ("broken.hwp", BAD_HWP, "application/octet-stream")),
            ("files", ("good.rtf", GOOD_RTF, "application/rtf")),
        ],
    )
    assert uploaded.status_code == 200, uploaded.text
    body = uploaded.json()
    assert body["success"] is True
    assert body["skipped_files"] == []
    files = {entry["filename"]: entry for entry in body["files"]}
    assert set(files) == {"good.rtf", "broken.hwp"}
    for name, original in {"good.rtf": GOOD_RTF, "broken.hwp": BAD_HWP}.items():
        artifact = client.get(files[name]["artifact_url"])
        assert artifact.status_code == 200, artifact.text
        assert artifact.content == original

    broken, good = files["broken.hwp"], files["good.rtf"]
    assert broken["markdown_file"] is None
    assert broken["markdown_artifact_url"] is None
    if enabled:
        assert good["markdown_file"] == "good.md"
        markdown = client.get(good["markdown_artifact_url"])
        assert markdown.status_code == 200, markdown.text
        assert "OpenDocKit Gateway smoke test" in markdown.text
    else:
        assert good["markdown_file"] is None
        assert good["markdown_artifact_url"] is None
