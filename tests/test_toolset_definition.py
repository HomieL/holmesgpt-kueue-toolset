"""Static checks on toolset/kueue.yaml: structure, parameters and script hygiene."""

from __future__ import annotations

import re
import subprocess
from typing import Any

import pytest

from conftest import _bash, load_tools, render_script

TOOLS = load_tools()
JINJA_VAR = re.compile(r"\{\{\s*(\w+)\s*\}\}")
# The only place a parameter may be interpolated: alone on the right-hand side of a
# KQ_ variable assignment, where shlex.quote makes it a single shell word.
SAFE_ASSIGNMENT = re.compile(r"^\s*KQ_[A-Z_]+=\{\{ \w+ \}\}$")


def test_toolset_metadata(toolset: dict[str, Any]) -> None:
    for key in ("description", "docs_url", "icon_url", "prerequisites", "llm_instructions", "tools"):
        assert toolset.get(key), f"toolset is missing {key}"


def test_prerequisites_are_read_only(toolset: dict[str, Any]) -> None:
    for prerequisite in toolset["prerequisites"]:
        command = prerequisite["command"]
        assert command.split()[0] in {"kubectl", "jq"}, command
        if command.startswith("kubectl"):
            assert command.split()[1] in {"version", "get"}, command


def test_tool_names_are_unique_and_prefixed() -> None:
    assert len(TOOLS) == 6
    for name in TOOLS:
        assert re.fullmatch(r"kueue_[a-z_]+", name), name


def test_llm_instructions_only_mention_existing_tools(toolset: dict[str, Any]) -> None:
    mentioned = set(re.findall(r"\bkueue_[a-z_]+\b", toolset["llm_instructions"]))
    assert mentioned, "llm_instructions should point the model at the tools"
    assert mentioned <= set(TOOLS), f"unknown tools: {mentioned - set(TOOLS)}"
    for name, tool in TOOLS.items():
        assert set(re.findall(r"\bkueue_[a-z_]+\b", tool["description"])) <= set(TOOLS), name


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_tool_shape(name: str) -> None:
    tool = TOOLS[name]
    for key in ("description", "user_description", "parameters", "script"):
        assert tool.get(key), f"{name} is missing {key}"
    assert tool["script"].startswith("#!/bin/bash\n")
    for param_name, spec in tool["parameters"].items():
        assert spec.get("type") == "string", f"{name}.{param_name}"
        assert spec.get("description"), f"{name}.{param_name} has no description"


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_every_parameter_is_declared_and_used(name: str) -> None:
    tool = TOOLS[name]
    declared = set(tool["parameters"])
    in_script = set(JINJA_VAR.findall(tool["script"]))
    in_user_description = set(JINJA_VAR.findall(tool["user_description"]))
    assert in_script == declared, f"script uses {in_script}, declares {declared}"
    assert in_user_description <= declared


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_parameters_only_reach_the_shell_through_validated_variables(name: str) -> None:
    script = TOOLS[name]["script"]
    lines_with_params = [line for line in script.splitlines() if "{{" in line]
    for line in lines_with_params:
        assert SAFE_ASSIGNMENT.match(line), f"unsafe interpolation in {name}: {line.strip()}"

    for variable in re.findall(r"^\s*(KQ_[A-Z_]+)=\{\{", script, flags=re.MULTILINE):
        assert f'[[ "${variable}" =~ $KQ_NAME_RE ]]' in script, (
            f"{name}: {variable} is never validated against KQ_NAME_RE"
        )


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_scripts_are_read_only(name: str) -> None:
    script = TOOLS[name]["script"]
    verbs = set(re.findall(r"\bkubectl\s+(\w+)", script))
    assert verbs <= {"get"}, f"{name} runs kubectl {verbs - {'get'}}"


@pytest.mark.parametrize("name", sorted(TOOLS))
def test_rendered_script_is_valid_bash(name: str) -> None:
    tool = TOOLS[name]
    params = {param: "example" for param in tool["parameters"]}
    result = subprocess.run(
        [_bash(), "-n"],
        input=render_script(tool, params),
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
