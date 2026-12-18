import os

import pytest
from deerflow_extension_api import (
    CapabilityUnavailableError,
    DocumentConverterRegistry,
    TestRegistry,
)

from deerflow_extension_opendockit import DEFAULT_SUFFIXES, Converter, install


def test_registers_one_converter_for_the_default_suffixes():
    registry = TestRegistry(document_converters=True)
    assert install(registry, {}) is None
    suffixes, convert = registry.document_converters["opendockit"]
    assert suffixes == DEFAULT_SUFFIXES
    assert isinstance(convert, Converter)
    assert list(registry.document_converters) == ["opendockit"]


def test_a_host_without_document_converters_gets_an_actionable_error():
    with pytest.raises(CapabilityUnavailableError, match="DocumentConverterRegistry"):
        install(TestRegistry(), {})
    with pytest.raises(CapabilityUnavailableError):
        install(object(), {})


def test_operator_can_narrow_the_suffixes():
    registry = TestRegistry(document_converters=True)
    install(registry, {"suffixes": [".hwp", ".hwpx"]})
    assert registry.document_converters["opendockit"][0] == (".hwp", ".hwpx")


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({"sufixes": [".hwp"]}, "Unknown opendockit setting: sufixes"),
        ({"suffixes": ".hwp"}, "suffixes must be a list"),
        ({"suffixes": []}, "suffixes must be a list"),
        ({"suffixes": [".hwp", 3]}, "suffixes must be a list"),
        ({"timeout_seconds": 0}, "timeout_seconds"),
        ({"timeout_seconds": "60"}, "timeout_seconds"),
        ({"timeout_seconds": True}, "timeout_seconds"),
        ({"memory_limit_mb": 16}, "memory_limit_mb"),
        ({"memory_limit_mb": 1023}, "memory_limit_mb"),
        ({"memory_limit_mb": 512.5}, "memory_limit_mb"),
        ({"max_concurrent": 0}, "max_concurrent"),
        ({"max_concurrent": 64}, "max_concurrent"),
        ({"libreoffice": "yes"}, "libreoffice must be a boolean"),
    ],
)
def test_a_wrong_setting_stops_the_install_and_registers_nothing(config, message):
    registry = TestRegistry(document_converters=True)
    with pytest.raises(ValueError, match=message):
        install(registry, config)
    assert registry.document_converters == {}


def test_libreoffice_stays_off_unless_the_operator_decides_otherwise(monkeypatch):
    monkeypatch.delenv("OPENDOCKIT_SOFFICE", raising=False)
    install(TestRegistry(document_converters=True), {"libreoffice": True})
    assert "OPENDOCKIT_SOFFICE" not in os.environ

    install(TestRegistry(document_converters=True), {})
    assert os.environ["OPENDOCKIT_SOFFICE"] == ""

    monkeypatch.setenv("OPENDOCKIT_SOFFICE", "/opt/libreoffice/program/soffice")
    install(TestRegistry(document_converters=True), {})
    assert os.environ["OPENDOCKIT_SOFFICE"] == "/opt/libreoffice/program/soffice"


def test_a_failed_install_leaves_the_environment_alone(monkeypatch):
    monkeypatch.delenv("OPENDOCKIT_SOFFICE", raising=False)
    with pytest.raises(CapabilityUnavailableError):
        install(TestRegistry(), {})
    assert "OPENDOCKIT_SOFFICE" not in os.environ

    class Refusing:
        def document_converter(self, name, suffixes, convert):
            raise ValueError("refused")

    registry = TestRegistry()
    registry.provide(DocumentConverterRegistry, Refusing())
    with pytest.raises(ValueError, match="refused"):
        install(registry, {})
    assert "OPENDOCKIT_SOFFICE" not in os.environ
