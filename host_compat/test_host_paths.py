"""Host behaviour that must not depend on whether this extension is installed.

Installing the extension brings OpenDocKit, which needs a newer
charset-normalizer than the host locks. These tests use only the host, so the
same file runs in the locked host environment and in the one with the extension
installed. They import nothing from the extension.
"""

import asyncio
import io
import os
import re
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

HOST_BACKEND = Path(__file__).resolve().parents[2] / "host" / "backend"
KOREAN = "분기 실적 보고서"
JAPANESE = "四半期の業績報告書"


def _docx(text: str) -> bytes:
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>"
        ),
        "word/document.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
        ),
    }
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return data.getvalue()


def _xlsx(text: str) -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    book.active.append(["Region", text])
    book.active.append(["Seoul", 12])
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def _pptx(text: str) -> bytes:
    from pptx import Presentation

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[0])
    slide.shapes.title.text = text
    data = io.BytesIO()
    deck.save(data)
    return data.getvalue()


def _pdf(text: str) -> bytes:
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        data += b"%010d 00000 n \n" % offset
    data += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(data)


BUILT_IN = {
    "report.docx": (_docx, KOREAN),
    "sales.xlsx": (_xlsx, KOREAN),
    "plan.pptx": (_pptx, KOREAN),
    "notice.pdf": (_pdf, "Quarterly business review"),
}


@pytest.mark.parametrize("name", sorted(BUILT_IN))
def test_built_in_conversion(tmp_path, name):
    from deerflow.utils.file_conversion import convert_file_to_markdown

    build, text = BUILT_IN[name]
    source = tmp_path / name
    source.write_bytes(build(text))

    companion = asyncio.run(convert_file_to_markdown(source))

    assert companion is not None
    assert text in companion.read_text(encoding="utf-8")


def _local_runtime(tmp_path: Path) -> SimpleNamespace:
    for sub in ("workspace", "uploads", "outputs"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    thread_data = {
        f"{sub}_path": str(tmp_path / sub)
        for sub in ("workspace", "uploads", "outputs")
    }
    return SimpleNamespace(
        state={"sandbox": {"sandbox_id": "local:t1"}, "thread_data": thread_data},
        context={"thread_id": "t1"},
    )


def _read(tmp_path, monkeypatch, name: str, data: bytes) -> str:
    from deerflow.sandbox.local.local_sandbox import LocalSandbox
    from deerflow.sandbox.tools import read_file_tool

    runtime = _local_runtime(tmp_path)
    (tmp_path / "uploads" / name).write_bytes(data)
    monkeypatch.setattr(
        "deerflow.sandbox.tools.ensure_sandbox_initialized",
        lambda runtime: LocalSandbox("t1"),
    )
    monkeypatch.setattr(
        "deerflow.sandbox.tools.ensure_thread_directories_exist", lambda runtime: None
    )
    return read_file_tool.func(
        runtime=runtime,
        description="read an upload",
        path=f"/mnt/user-data/uploads/{name}",
    )


def test_read_file_returns_utf8_text(tmp_path, monkeypatch):
    assert KOREAN in _read(tmp_path, monkeypatch, "notes.txt", KOREAN.encode("utf-8"))


@pytest.mark.parametrize(
    ("text", "encoding"),
    [(KOREAN, "cp949"), (JAPANESE, "shift_jis"), ("café déjà réglé", "cp1252")],
)
def test_read_file_does_not_guess_the_encoding_of_other_text(
    tmp_path, monkeypatch, text, encoding
):
    result = _read(tmp_path, monkeypatch, "notes.txt", text.encode(encoding))

    assert text not in result
    assert "binary" in result.lower(), result


def test_json_of_a_sandbox_response_is_read_as_utf8():
    # The sandbox backends read their HTTP answers with requests' json().
    import requests

    response = requests.Response()
    response.status_code = 200
    response._content = ('{"name": "%s", "ok": true}' % KOREAN).encode("utf-8")

    assert response.json() == {"name": KOREAN, "ok": True}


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
    + "\nuploads:\n  auto_convert_documents: true\n",
    encoding="utf-8",
)
os.environ["DEER_FLOW_HOME"] = str(home)
os.environ["DEER_FLOW_CONFIG_PATH"] = str(config)
os.environ["DEER_FLOW_EXTENSIONS_CONFIG_PATH"] = str(prepare_hermetic_extras(home))
uvicorn.run("app.gateway.app:app", host="127.0.0.1", port=0, log_level="info")
"""


@pytest.fixture
def gateway(tmp_path):
    """A Gateway of the host alone: no extension is configured."""
    if not (HOST_BACKEND / "app" / "gateway" / "app.py").is_file():
        pytest.fail("Expected the DeerFlow checkout at ../host, as in extension CI")
    env = {
        "PATH": os.defpath,
        "HOME": str(tmp_path),
        "PYTHONPATH": os.pathsep.join([str(HOST_BACKEND), str(HOST_BACKEND / "tests")]),
        "AUTH_JWT_SECRET": "isolated-opendockit-http-test-only",
    }
    log = tmp_path / "gateway.log"
    with log.open("w", encoding="utf-8") as output:
        proc = subprocess.Popen(
            [sys.executable, "-c", START_GATEWAY, str(tmp_path)],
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
                    yield client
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


def test_uploads_over_http(gateway):
    client = gateway
    registration = client.post(
        "/api/v1/auth/register",
        json={"email": "host-paths@example.com", "password": "gateway-test-only-123"},
    )
    assert registration.status_code == 201, registration.text
    headers = {"X-CSRF-Token": client.cookies.get("csrf_token")}
    thread_id = str(uuid4())
    thread = client.post(
        "/api/threads", json={"thread_id": thread_id, "metadata": {}}, headers=headers
    )
    assert thread.status_code == 200, thread.text

    sent = {
        "korean.txt": (KOREAN + "\n").encode("cp949"),
        "japanese.csv": ("項目,値\n" + JAPANESE + ",12\n").encode("shift_jis"),
        "report.docx": _docx(KOREAN),
    }
    uploaded = client.post(
        f"/api/threads/{thread_id}/uploads",
        headers=headers,
        files=[
            ("files", (name, data, "application/octet-stream"))
            for name, data in sent.items()
        ],
    )
    assert uploaded.status_code == 200, uploaded.text
    body = uploaded.json()
    assert body["success"] is True
    assert body["skipped_files"] == []
    files = {entry["filename"]: entry for entry in body["files"]}
    assert set(files) == set(sent)
    for name, data in sent.items():
        stored = client.get(files[name]["artifact_url"])
        assert stored.status_code == 200, stored.text
        assert stored.content == data

    assert files["korean.txt"]["markdown_file"] is None
    assert files["japanese.csv"]["markdown_file"] is None
    assert files["report.docx"]["markdown_file"] == "report.md"
    markdown = client.get(files["report.docx"]["markdown_artifact_url"])
    assert markdown.status_code == 200, markdown.text
    assert KOREAN in markdown.text
