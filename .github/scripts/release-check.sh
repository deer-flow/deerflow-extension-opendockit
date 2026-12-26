#!/usr/bin/env bash
# Adapted from @hyeonsang010716’s verified no-publish pilot (7f48a47).
# Release check of this extension (release_check = true in deerflow-compatibility.toml).
#
# The DevOps runner starts this in the host's backend directory after it has
# installed the candidate wheel in the host environment (DEERFLOW_PYTHON).
# Installing the extension moves a package that the host locks, so this builds
# the locked host once more without the extension, records what differs, and
# runs the same host tests in both.
set -euo pipefail

HOST_TESTS=(
  tests/test_file_conversion.py
  tests/test_file_conversion_cancellation.py
  tests/test_converters.py
  tests/test_uploads_router.py
  tests/test_upload_companions.py
  tests/test_uploads_manager.py
  tests/test_client_upload_snapshot.py
  tests/test_read_file_tool_binary.py
  tests/test_local_sandbox_encoding.py
  tests/test_readability.py
)

scratch="$(mktemp -d)"
trap 'rm -rf "$scratch"' EXIT
locked="$scratch/locked"
UV_PROJECT_ENVIRONMENT="$locked" uv sync --locked --group dev

"$DEERFLOW_PYTHON" "$DEERFLOW_EXTENSION_SOURCE/host_compat/compare_environments.py" \
  "$locked/bin/python" "$DEERFLOW_PYTHON" | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"

for python in "$locked/bin/python" "$DEERFLOW_PYTHON"; do
  PYTHONPATH=. "$python" -m pytest -q "${HOST_TESTS[@]}"
  "$python" -m pytest -q "$DEERFLOW_EXTENSION_SOURCE/host_compat"
done
