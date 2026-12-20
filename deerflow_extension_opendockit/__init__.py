# Copyright (c) 2026 hyeonsang010716
# SPDX-License-Identifier: MIT

"""Convert uploads DeerFlow does not read itself to Markdown with OpenDocKit."""

from __future__ import annotations

import os
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from deerflow_extension_api import (
    DocumentConverterRegistry,
    extension,
    require_capability,
)

#: Formats OpenDocKit reads and DeerFlow does not convert itself.
DEFAULT_SUFFIXES = (
    ".doc",
    ".ppt",
    ".rtf",
    ".odt",
    ".ods",
    ".odp",
    ".hwp",
    ".hwpx",
    ".eml",
    ".mbox",
)

_KNOWN_KEYS = frozenset(
    {"suffixes", "timeout_seconds", "memory_limit_mb", "max_concurrent", "libreoffice"}
)
#: OpenDocKit reads this in its worker: empty means "never start LibreOffice".
_SOFFICE_VARIABLE = "OPENDOCKIT_SOFFICE"


@dataclass(frozen=True)
class Settings:
    suffixes: tuple[str, ...] = DEFAULT_SUFFIXES
    timeout_seconds: float = 120.0
    memory_limit_mb: int = 2048
    max_concurrent: int = 2
    libreoffice: bool = False

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> Settings:
        if unknown := sorted(set(config) - _KNOWN_KEYS):
            raise ValueError(f"Unknown opendockit setting: {unknown[0]}")
        settings = cls(**{key: config[key] for key in _KNOWN_KEYS if key in config})
        suffixes = settings.suffixes
        if (
            isinstance(suffixes, str)
            or not isinstance(suffixes, list | tuple)
            or not suffixes
            or not all(isinstance(item, str) for item in suffixes)
        ):
            raise ValueError(
                "suffixes must be a list of suffixes such as ['.hwp', '.doc']"
            )
        if (
            type(settings.timeout_seconds) not in (int, float)
            or not 0 < settings.timeout_seconds <= 3600
        ):
            raise ValueError(
                "timeout_seconds must be a number of seconds above 0 and at most 3600"
            )
        # On Linux the limit counts address space, and a worker starts with about
        # 0.55 GB of it: under a limit below that no document converts at all.
        if type(settings.memory_limit_mb) is not int or settings.memory_limit_mb < 1024:
            raise ValueError("memory_limit_mb must be an integer of at least 1024")
        if (
            type(settings.max_concurrent) is not int
            or not 1 <= settings.max_concurrent <= 32
        ):
            raise ValueError("max_concurrent must be an integer from 1 to 32")
        if type(settings.libreoffice) is not bool:
            raise ValueError("libreoffice must be a boolean")
        return cls(
            tuple(suffixes),
            float(settings.timeout_seconds),
            settings.memory_limit_mb,
            settings.max_concurrent,
            settings.libreoffice,
        )


class Converter:
    """One document to Markdown, in a worker process that is ended at its limits.

    The host calls this from worker threads, several at once, and cannot stop a
    call. Each call starts its own process, so a document that runs out of time
    or memory ends that process and nothing else.
    """

    def __init__(self, settings: Settings) -> None:
        self._timeout = settings.timeout_seconds
        self._memory_limit = settings.memory_limit_mb * 1024 * 1024
        # Peak memory stays near max_concurrent x memory_limit_mb however many uploads arrive.
        self._slots = threading.BoundedSemaphore(settings.max_concurrent)

    def __call__(self, path: Path) -> str:
        from opendockit import convert_file_isolated

        with self._slots:
            return convert_file_isolated(
                path, memory_limit=self._memory_limit, timeout=self._timeout
            ).text


@extension(api="0.2.16", name="opendockit")
def install(registry, config):
    """Register OpenDocKit as the converter of the configured suffixes."""
    settings = Settings.from_config(config)
    converters = require_capability(registry, DocumentConverterRegistry)
    converters.document_converter("opendockit", settings.suffixes, Converter(settings))
    if not settings.libreoffice:
        # Legacy .doc and .ppt are read in Python: LibreOffice is not started
        # on the host unless the operator asks for it. A value the operator
        # set for the variable is kept. Set only once the converter is
        # registered, so a refused install changes nothing.
        os.environ.setdefault(_SOFFICE_VARIABLE, "")
