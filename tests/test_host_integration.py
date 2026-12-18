"""The extension inside a real DeerFlow host: loader, registry and upload conversion."""

import asyncio
import os
import shutil
import subprocess
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from deerflow.extensions import reset_loaded_extensions, set_loaded_extensions
from deerflow.extensions.loader import ExtensionSpec, load_extensions
from deerflow.utils.file_conversion import (
    CONVERTIBLE_EXTENSIONS,
    convert_file_to_markdown,
    is_convertible_suffix,
)

from deerflow_extension_opendockit import DEFAULT_SUFFIXES, Converter, Settings

RTF = r"{\rtf1\ansi Quarterly {\b report} text\par Second paragraph\par}"
EML = "From: a@example.com\nTo: b@example.com\nSubject: Budget review\nMIME-Version: 1.0\nContent-Type: text/plain; charset=utf-8\n\nThe budget is approved.\n"
MBOX = "From a@example.com Thu Jan  1 00:00:00 2026\nFrom: a@example.com\nSubject: First message\n\nBody of the first message\n"
ODT_CONTENT = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.3"><office:body><office:text>'
    '<text:h text:outline-level="1">Meeting notes</text:h><text:p>Decisions of the week</text:p>'
    "</office:text></office:body></office:document-content>"
)


def _odt(path):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.text"
        )
        archive.writestr("content.xml", ODT_CONTENT)


@pytest.fixture
def host(monkeypatch):
    """Load the installed extension the way the Gateway does at startup."""
    monkeypatch.delenv("OPENDOCKIT_SOFFICE", raising=False)

    def load(config=None):
        loaded, diagnostics = load_extensions(
            [
                ExtensionSpec(
                    use="deerflow_extension_opendockit:install", config=config or {}
                )
            ]
        )
        assert not diagnostics, diagnostics
        set_loaded_extensions(loaded)
        return loaded

    yield load
    reset_loaded_extensions()


def test_host_loader_registers_the_converter_without_diagnostics(host):
    loaded = host()
    ((_, (name, suffixes, convert)),) = loaded.document_converters
    assert (name, suffixes) == ("opendockit", DEFAULT_SUFFIXES)
    assert callable(convert)
    for suffix in DEFAULT_SUFFIXES:
        assert is_convertible_suffix(suffix)


def test_default_suffixes_leave_the_formats_deerflow_converts_alone():
    assert not CONVERTIBLE_EXTENSIONS.intersection(DEFAULT_SUFFIXES)


def test_a_suffix_deerflow_converts_itself_is_refused_with_the_cause(monkeypatch):
    monkeypatch.delenv("OPENDOCKIT_SOFFICE", raising=False)
    loaded, diagnostics = load_extensions(
        [
            ExtensionSpec(
                use="deerflow_extension_opendockit:install",
                config={"suffixes": [".hwp", ".pdf"]},
            )
        ]
    )
    assert loaded.document_converters == ()
    assert len(diagnostics) == 1
    assert ".pdf" in str(diagnostics[0])


@pytest.mark.parametrize(
    ("name", "write", "expected"),
    [
        (
            "report.rtf",
            lambda path: path.write_text(RTF, encoding="ascii"),
            ["Quarterly", "**report**", "Second paragraph"],
        ),
        (
            "mail.eml",
            lambda path: path.write_text(EML, encoding="utf-8"),
            ["Budget review", "The budget is approved."],
        ),
        (
            "box.mbox",
            lambda path: path.write_text(MBOX, encoding="utf-8"),
            ["First message", "Body of the first message"],
        ),
        ("notes.odt", _odt, ["# Meeting notes", "Decisions of the week"]),
        ("NOTES.ODT", _odt, ["# Meeting notes"]),
    ],
)
def test_host_conversion_writes_the_markdown_companion(
    host, tmp_path, name, write, expected
):
    host()
    source = tmp_path / name
    write(source)
    output = asyncio.run(
        convert_file_to_markdown(source, output_path=tmp_path / "out.md")
    )
    assert output == tmp_path / "out.md"
    text = output.read_text(encoding="utf-8")
    for part in expected:
        assert part in text


def test_each_new_event_loop_converts(host, tmp_path):
    """DeerFlowClient and the project shelf run every conversion in a loop of its own."""
    host()
    for index in range(3):
        source = tmp_path / f"{index}.rtf"
        source.write_text(RTF.replace("Quarterly", f"Number{index}"), encoding="ascii")
        output = asyncio.run(convert_file_to_markdown(source))
        assert f"Number{index}" in output.read_text(encoding="utf-8")


OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


@pytest.mark.parametrize(
    ("name", "data"),
    [
        ("broken.hwp", OLE_SIGNATURE + b"\x00\x01garbage" * 50),
        ("broken.doc", OLE_SIGNATURE + b"\x00" * 600),
        ("broken.odt", b"PK\x03\x04 cut short"),
        ("empty.doc", b""),
    ],
)
def test_a_damaged_upload_fails_the_conversion_and_nothing_else(
    host, tmp_path, name, data
):
    host()
    source = tmp_path / name
    source.write_bytes(data)
    assert asyncio.run(convert_file_to_markdown(source)) is None
    assert not source.with_suffix(".md").exists()
    # The host is still serving conversions afterwards.
    good = tmp_path / "good.rtf"
    good.write_text(RTF, encoding="ascii")
    assert asyncio.run(convert_file_to_markdown(good)) is not None


def test_a_conversion_over_its_time_limit_is_ended(host, tmp_path):
    host({"timeout_seconds": 0.001})
    source = tmp_path / "report.rtf"
    source.write_text(RTF, encoding="ascii")
    assert asyncio.run(convert_file_to_markdown(source)) is None

    from opendockit import DocumentTooLargeError

    with pytest.raises(DocumentTooLargeError):
        Converter(Settings(timeout_seconds=0.001))(source)


def test_uploads_converted_at_once_all_finish(host, tmp_path):
    host()

    async def convert_all():
        sources = []
        for index in range(8):
            source = tmp_path / f"{index}.rtf"
            source.write_text(
                RTF.replace("Quarterly", f"Number{index}"), encoding="ascii"
            )
            sources.append(source)
        return await asyncio.gather(
            *(convert_file_to_markdown(source) for source in sources)
        )

    outputs = asyncio.run(convert_all())
    assert [
        f"Number{index}" in output.read_text(encoding="utf-8")
        for index, output in enumerate(outputs)
    ] == [True] * 8


def test_no_more_workers_run_at_once_than_configured(monkeypatch, tmp_path):
    import opendockit

    running = 0
    most = 0
    lock = threading.Lock()
    release = threading.Event()

    def fake_convert(path, *, memory_limit, timeout):
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
        release.wait(5)
        with lock:
            running -= 1
        return type("Result", (), {"text": "ok"})()

    monkeypatch.setattr(opendockit, "convert_file_isolated", fake_convert)
    convert = Converter(Settings(max_concurrent=2))
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(convert, tmp_path / "a.rtf") for _ in range(6)]
        threading.Timer(0.3, release.set).start()
        assert [future.result(timeout=10) for future in futures] == ["ok"] * 6
    assert most == 2


def test_limits_reach_the_worker(monkeypatch, tmp_path):
    import opendockit

    seen = {}

    def fake_convert(path, *, memory_limit, timeout):
        seen.update(path=path, memory_limit=memory_limit, timeout=timeout)
        return type("Result", (), {"text": "ok"})()

    monkeypatch.setattr(opendockit, "convert_file_isolated", fake_convert)
    assert (
        Converter(Settings(timeout_seconds=30, memory_limit_mb=512))(tmp_path / "a.hwp")
        == "ok"
    )
    assert seen == {
        "path": tmp_path / "a.hwp",
        "memory_limit": 512 * 1024 * 1024,
        "timeout": 30,
    }


def _descendants() -> set[int]:
    """Every process below this one. Workers are children of multiprocessing's
    fork server, so the direct children are not enough."""
    with subprocess.Popen(
        ["ps", "-A", "-o", "pid=,ppid="], stdout=subprocess.PIPE, text=True
    ) as ps:
        listing = ps.communicate()[0]
    children: dict[int, list[int]] = {}
    for line in listing.splitlines():
        pid, parent = (int(part) for part in line.split())
        if pid != ps.pid:  # ps lists itself, as a child of this process
            children.setdefault(parent, []).append(pid)
    found: set[int] = set()
    pending = [os.getpid()]
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in found:
                found.add(child)
                pending.append(child)
    return found


def _settled(before: set[int]) -> set[int]:
    """Processes that are still there two seconds after a conversion ended."""
    deadline = time.monotonic() + 2
    while (left := _descendants() - before) and time.monotonic() < deadline:
        time.sleep(0.05)
    return left


def _big_rtf(path, megabytes: int):
    """Enough work that a worker is still converting when a limit ends it."""
    paragraph = r"Lorem ipsum dolor sit amet {\b bold} text\par "
    path.write_text(
        r"{\rtf1\ansi " + paragraph * (megabytes * 1_000_000 // len(paragraph)) + "}",
        encoding="ascii",
    )
    return path


needs_ps = pytest.mark.skipif(
    shutil.which("ps") is None, reason="lists the worker processes with ps"
)


@needs_ps
@pytest.mark.parametrize(
    ("megabytes", "limits"),
    [
        (9, {"timeout_seconds": 0.05}),
        (46, {"memory_limit_mb": 64, "timeout_seconds": 3}),
    ],
    ids=["time", "memory"],
)
def test_a_worker_ended_at_a_limit_leaves_no_process_behind(
    tmp_path, megabytes, limits
):
    from opendockit import DocumentTooLargeError

    big = _big_rtf(tmp_path / "big.rtf", megabytes)
    small = tmp_path / "small.rtf"
    small.write_text(RTF, encoding="ascii")
    convert = Converter(Settings())
    assert "Quarterly" in convert(small)  # starts the fork server, which stays
    assert "Lorem ipsum" in convert(big)  # within the default limits it converts
    before = _descendants()

    # Below what a worker needs to start: macOS ends it once it holds 64 MB, and
    # Linux, where it cannot allocate, at the time limit.
    limited = Converter(Settings(**limits))
    for _ in range(3):
        with pytest.raises(DocumentTooLargeError):
            limited(big)
    assert _settled(before) == set()
    # The next document is converted as if nothing had happened.
    assert "Quarterly" in convert(small)
    assert _settled(before) == set()


@needs_ps
def test_finished_conversions_leave_no_process_behind(tmp_path):
    big = _big_rtf(tmp_path / "big.rtf", 9)
    small = tmp_path / "small.rtf"
    small.write_text(RTF, encoding="ascii")
    convert = Converter(Settings(max_concurrent=4))
    convert(small)
    before = _descendants()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(convert, [small, big] * 8))
    assert len(results) == 16 and all(results)
    assert _settled(before) == set()
