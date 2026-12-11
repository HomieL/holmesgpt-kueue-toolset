"""Shared helpers: load the toolset and run its tool scripts the way HolmesGPT does.

HolmesGPT runs a YAML tool's `script` in three steps: `os.path.expandvars` on the
raw script, Jinja2 rendering with every parameter passed through `shlex.quote`,
then `/bin/bash` on the result. `render_script` reproduces that, and `ToolRunner`
executes the rendered script against a stub `kubectl` that serves canned JSON,
so the tools' jq logic and input validation can be tested without a cluster.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml
from jinja2 import Template

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLSET_FILE = REPO_ROOT / "toolset" / "kueue.yaml"
TOOLSET_NAME = "kueue/core"
KUBECTL_STUB = Path(__file__).resolve().parent / "stubs" / "kubectl"


def load_toolset() -> dict[str, Any]:
    return yaml.safe_load(TOOLSET_FILE.read_text(encoding="utf-8"))["toolsets"][TOOLSET_NAME]


def load_tools() -> dict[str, dict[str, Any]]:
    return {tool["name"]: tool for tool in load_toolset()["tools"]}


def _sanitize(value: Any) -> str:
    # Mirrors holmes.core.tools.sanitize
    text = str(value)
    return "" if text == "" else shlex.quote(text)


def render_script(tool: dict[str, Any], params: dict[str, Any]) -> str:
    script = os.path.expandvars(tool["script"])
    return Template(script).render({k: _sanitize(v) for k, v in params.items()})


def _bash() -> str:
    bash = os.environ.get("BASH_FOR_TESTS") or shutil.which("bash")
    if not bash:
        pytest.skip("bash is not available")
    return bash


def _shell_path(path: Path) -> str:
    """A path as bash sees it (Git Bash on Windows uses /c/... paths)."""
    if os.name != "nt":
        return str(path)
    cygpath = shutil.which("cygpath")
    if cygpath:
        return subprocess.run(
            [cygpath, "-u", str(path)], capture_output=True, text=True, check=True
        ).stdout.strip()
    return path.as_posix()


@dataclass
class ToolResult:
    output: str
    returncode: int
    kubectl_calls: list[str]

    def json(self) -> Any:
        return json.loads(self.output)


class ToolRunner:
    """Runs a tool script with `kubectl` replaced by tests/stubs/kubectl.

    Register responses with `route(pattern, payload, exit_code)`. `pattern` is a
    bash glob matched against kubectl's full argument string; the first match wins.
    """

    def __init__(self, workdir: Path) -> None:
        self._workdir = workdir
        self._routes: list[tuple[str, Path, int]] = []
        self._tools = load_tools()

    def route(self, pattern: str, payload: Any, exit_code: int = 0) -> None:
        body = payload if isinstance(payload, str) else json.dumps(payload)
        path = self._workdir / f"response_{len(self._routes)}.out"
        path.write_text(body, encoding="utf-8", newline="\n")
        self._routes.append((pattern, path, exit_code))

    def run(self, tool_name: str, **params: Any) -> ToolResult:
        routes_file = self._workdir / "routes.tsv"
        routes_file.write_text(
            "".join(f"{p}\t{_shell_path(f)}\t{c}\n" for p, f, c in self._routes),
            encoding="utf-8",
            newline="\n",
        )
        calls_file = self._workdir / "calls.log"
        calls_file.write_text("", encoding="utf-8")
        script_file = self._workdir / "tool.sh"
        script_file.write_text(
            render_script(self._tools[tool_name], params), encoding="utf-8", newline="\n"
        )

        stub_dir = self._workdir / "bin"
        stub_dir.mkdir(exist_ok=True)
        shutil.copyfile(KUBECTL_STUB, stub_dir / "kubectl")
        launcher = (
            f'export PATH="{_shell_path(stub_dir)}:$PATH"; '
            f'export KUBECTL_STUB_ROUTES="{_shell_path(routes_file)}"; '
            f'export KUBECTL_STUB_CALLS="{_shell_path(calls_file)}"; '
            f'chmod +x "{_shell_path(stub_dir / "kubectl")}"; '
            f'exec bash "{_shell_path(script_file)}"'
        )
        proc = subprocess.run(
            [_bash(), "-c", launcher],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        calls = [line for line in calls_file.read_text(encoding="utf-8").splitlines() if line]
        return ToolResult(
            output=(proc.stdout + proc.stderr).replace("\r\n", "\n"),
            returncode=proc.returncode,
            kubectl_calls=calls,
        )


@pytest.fixture(scope="session")
def toolset() -> dict[str, Any]:
    return load_toolset()


@pytest.fixture(scope="session")
def tools() -> dict[str, dict[str, Any]]:
    return load_tools()


@pytest.fixture
def runner(tmp_path: Path) -> ToolRunner:
    if not shutil.which("jq"):
        pytest.skip("jq is not available")
    return ToolRunner(tmp_path)
