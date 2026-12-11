"""Keep the deploy files and eval scenarios consistent with the toolset."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import REPO_ROOT, load_toolset

EVALS_DIR = REPO_ROOT / "evals"
EVAL_DIRS = sorted(p for p in EVALS_DIR.iterdir() if p.is_dir())


def _cluster_role_rules() -> list[dict]:
    docs = yaml.safe_load_all((REPO_ROOT / "deploy" / "rbac.yaml").read_text(encoding="utf-8"))
    return next(d for d in docs if d and d["kind"] == "ClusterRole")["rules"]


def _allows(rules: list[dict], group: str, resource: str, verb: str) -> bool:
    return any(
        group in rule["apiGroups"] and resource in rule["resources"] and verb in rule["verbs"]
        for rule in rules
    )


def test_helm_values_are_in_sync() -> None:
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "render_helm_values.py"), "--check"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_helm_values_embed_the_toolset_unchanged() -> None:
    values = yaml.safe_load((REPO_ROOT / "deploy" / "helm-values.yaml").read_text(encoding="utf-8"))
    embedded = dict(values["toolsets"]["kueue/core"])
    assert embedded.pop("enabled") is True
    assert embedded == load_toolset()
    assert values["customClusterRoleRules"] == _cluster_role_rules()


@pytest.mark.parametrize(
    ("group", "resource", "verb"),
    [
        ("kueue.x-k8s.io", "workloads", "list"),
        ("kueue.x-k8s.io", "localqueues", "get"),
        ("kueue.x-k8s.io", "localqueues", "list"),
        ("kueue.x-k8s.io", "clusterqueues", "get"),
        ("kueue.x-k8s.io", "clusterqueues", "list"),
        ("kueue.x-k8s.io", "admissionchecks", "get"),
        ("visibility.kueue.x-k8s.io", "clusterqueues/pendingworkloads", "get"),
        ("", "pods", "list"),
        ("", "events", "list"),
        ("", "namespaces", "get"),
        ("", "configmaps", "list"),
        ("batch", "jobs", "get"),
    ],
)
def test_rbac_covers_what_the_tools_read(group: str, resource: str, verb: str) -> None:
    assert _allows(_cluster_role_rules(), group, resource, verb)


def test_rbac_is_read_only() -> None:
    for rule in _cluster_role_rules():
        assert set(rule["verbs"]) <= {"get", "list", "watch"}, rule


def test_there_are_eval_scenarios() -> None:
    assert len(EVAL_DIRS) >= 6


@pytest.mark.parametrize("eval_dir", EVAL_DIRS, ids=lambda p: p.name)
def test_eval_scenario_is_complete(eval_dir: Path) -> None:
    test_case = yaml.safe_load((eval_dir / "test_case.yaml").read_text(encoding="utf-8"))
    for key in ("user_prompt", "expected_output", "before_test", "after_test"):
        assert test_case.get(key), f"{eval_dir.name} is missing {key}"

    toolsets = yaml.safe_load((eval_dir / "toolsets.yaml").read_text(encoding="utf-8"))["toolsets"]
    assert toolsets["kueue/core"]["enabled"] is True

    manifests = [d for d in yaml.safe_load_all((eval_dir / "manifest.yaml").read_text(encoding="utf-8")) if d]
    assert manifests, f"{eval_dir.name}/manifest.yaml is empty"


@pytest.mark.parametrize("eval_dir", EVAL_DIRS, ids=lambda p: p.name)
def test_eval_scenario_stays_in_its_own_namespace(eval_dir: Path) -> None:
    number = eval_dir.name.split("_", 1)[0]
    namespace = f"app-{number}"
    test_case_text = (eval_dir / "test_case.yaml").read_text(encoding="utf-8")
    manifests = [d for d in yaml.safe_load_all((eval_dir / "manifest.yaml").read_text(encoding="utf-8")) if d]

    for manifest in manifests:
        metadata = manifest["metadata"]
        if manifest["kind"] == "Namespace":
            assert metadata["name"] == namespace
        elif "namespace" in metadata:
            assert metadata["namespace"] == namespace, metadata
        else:
            # Cluster-scoped objects are prefixed so scenarios can run side by side.
            assert metadata["name"].startswith(namespace), metadata

    other_namespaces = set(re.findall(r"\bapp-\d{3}\b", test_case_text)) - {namespace}
    assert not other_namespaces, f"{eval_dir.name} refers to {other_namespaces}"
