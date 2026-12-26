# deerflow-extension-opendockit

Converts uploads that DeerFlow does not read itself to Markdown with
[OpenDocKit](https://github.com/hyeonsang010716/OpenDocKit):

| Format | Suffixes |
| --- | --- |
| Legacy Word and PowerPoint | `.doc`, `.ppt` |
| Hangul (HWP, HWPX) | `.hwp`, `.hwpx` |
| OpenDocument | `.odt`, `.ods`, `.odp` |
| Rich Text | `.rtf` |
| Mail | `.eml`, `.mbox` |

PDF, `.docx`, `.pptx`, `.xls` and `.xlsx` stay with DeerFlow's own converters.

Once the extension is loaded, a file with one of these suffixes gets a Markdown
companion wherever DeerFlow converts documents: thread uploads, queued
attachments and project documents. Nothing is converted unless
`uploads.auto_convert_documents` is `true`.

## Requirements

A DeerFlow host with the document converter capability
(`deerflow-extension-api>=0.2.16`). On an older host the extension fails to load
with a message that names the missing capability.

## Configuration

```yaml
uploads:
  auto_convert_documents: true

plugins:
  - use: deerflow_extension_opendockit:install
    config: {}
```

Every setting is optional:

| Setting | Default | Meaning |
| --- | --- | --- |
| `suffixes` | the ten suffixes above | The suffixes to convert. A suffix DeerFlow converts itself is refused when the extension loads. |
| `timeout_seconds` | `120` | Time limit of one conversion. |
| `memory_limit_mb` | `2048` | Memory limit of one conversion, at least `1024`. On Linux it counts address space, of which a worker has about 0.55 GB before it reads a document. |
| `max_concurrent` | `2` | Conversions running at the same time. Further ones wait. |
| `libreoffice` | `false` | Let OpenDocKit use a LibreOffice it finds on the host for `.doc` and `.ppt`. |

## How a document is converted

Documents come from users, so each one is converted in a worker process of its
own. A conversion that passes its time or memory limit ends that process. The
upload is kept, without a Markdown companion, and the Gateway and other
conversions are not affected. Plan for up to `max_concurrent` times
`memory_limit_mb` of memory.

Conversion is offline: nothing is sent to a model or any other service.

OpenDocKit reads a file as the format its content has. A text file named
`notes.hwp` is converted as text.

### LibreOffice

OpenDocKit reads `.doc` and `.ppt` in Python. It can also hand them to
LibreOffice when one is installed. This extension keeps that off by default: when
`OPENDOCKIT_SOFFICE` is not set in the Gateway's environment, it sets it to an
empty value as it loads. To use LibreOffice, set `libreoffice: true`, or set
`OPENDOCKIT_SOFFICE` to the path of the program yourself.

## Development

Run the tests in a DeerFlow test environment with this package installed:

```sh
python -m pytest tests -q
```

`tests/test_host_integration.py` loads the extension through the host's own
loader and converts documents through the host's conversion function.

### What installing it changes in the host

OpenDocKit needs `charset-normalizer` 3.5 or later, and DeerFlow locks an earlier
one, so installing this package moves that one package of the host. The release
check of this repository, `.github/scripts/release-check.sh`, builds the locked
host environment once more without this package on the same DeerFlow commit,
writes the packages that differ and the result of `uv pip check` to the job
summary, and runs the same host tests in both: the host's own tests of uploads,
conversion and file reading, and `host_compat/`, which uses only the host. It
fails when another package of the host moves or a new conflict appears.

The check runs in the CI of every pull request and on the wheel of a version
candidate. A tag reuses a candidate that passed it, or runs it again on a wheel
built from the tag, so a release is not published without it.
