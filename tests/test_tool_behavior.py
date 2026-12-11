"""Run each tool script against a stubbed kubectl and check what it reports."""

from __future__ import annotations

import json
from typing import Any

import pytest

from conftest import ToolRunner, load_tools

NS = "ml-team"


def _section(output: str, header: str) -> Any:
    """Parse the JSON printed after a `--- header ... ---` line."""
    after = output.split(header, 1)[1].split("\n", 1)[1]
    body = after.split("\n---", 1)[0]
    return json.loads(body)


def _workload(name: str, owner: str, conditions: list[dict[str, str]], **status: Any) -> dict[str, Any]:
    return {
        "metadata": {
            "name": name,
            "namespace": NS,
            "ownerReferences": [{"kind": "Job", "name": owner}],
        },
        "spec": {
            "queueName": "team-a-queue",
            "active": True,
            "priority": 0,
            "podSets": [{"name": "main", "count": 1, "template": {}}],
        },
        "status": {"conditions": conditions, **status},
    }


# --- input validation ------------------------------------------------------

INJECTION_ATTEMPTS = [
    "x; touch pwned",
    "$(id)",
    "`id`",
    "a b",
    "../etc",
    "Upper-Case",
    "-o=json",
    "name\nkubectl delete ns default",
]


@pytest.mark.parametrize("name", sorted(load_tools()))
@pytest.mark.parametrize("value", INJECTION_ATTEMPTS)
def test_untrusted_parameters_are_rejected_before_kubectl_runs(
    runner: ToolRunner, name: str, value: str
) -> None:
    params = {param: value for param in load_tools()[name]["parameters"]}
    result = runner.run(name, **params)

    assert result.returncode == 1
    assert result.output.startswith("Invalid ")
    assert result.kubectl_calls == []


# --- kueue_find_workload ---------------------------------------------------


def test_find_workload_reports_conditions_for_the_owning_job(runner: ToolRunner) -> None:
    quota_message = (
        "couldn't assign flavors to pod set main: insufficient quota for "
        "example.com/fake-gpu in flavor default-flavor, request > maximum capacity (3 > 2)"
    )
    runner.route(
        f"get workloads.kueue.x-k8s.io --namespace={NS} -o json",
        {
            "items": [
                _workload(
                    "job-gpu-train-3f2a1",
                    "gpu-train",
                    [{"type": "QuotaReserved", "status": "False", "reason": "Pending", "message": quota_message}],
                    resourceRequests=[{"name": "main", "resources": {"example.com/fake-gpu": "3"}}],
                ),
                _workload("job-other-9c8d7", "other", []),
            ]
        },
    )

    result = runner.run("kueue_find_workload", namespace=NS, owner_name="gpu-train")

    assert result.returncode == 0, result.output
    workloads = result.json()["workloads"]
    assert [w["name"] for w in workloads] == ["job-gpu-train-3f2a1"]
    workload = workloads[0]
    assert workload["owners"] == ["Job/gpu-train"]
    assert workload["queueName"] == "team-a-queue"
    assert workload["podSets"] == [{"name": "main", "count": 1}]
    assert workload["conditions"][0]["message"] == quota_message
    assert workload["totalRequests"][0]["resources"] == {"example.com/fake-gpu": "3"}


def test_find_workload_matches_by_workload_name(runner: ToolRunner) -> None:
    runner.route(
        f"get workloads.kueue.x-k8s.io --namespace={NS} -o json",
        {"items": [_workload("job-gpu-train-3f2a1", "gpu-train", [])]},
    )

    result = runner.run("kueue_find_workload", namespace=NS, owner_name="job-gpu-train-3f2a1")

    assert [w["name"] for w in result.json()["workloads"]] == ["job-gpu-train-3f2a1"]


def test_find_workload_points_to_the_label_check_when_nothing_matches(runner: ToolRunner) -> None:
    runner.route(f"get workloads.kueue.x-k8s.io --namespace={NS} -o json", {"items": []})

    result = runner.run("kueue_find_workload", namespace=NS, owner_name="legacy-batch-job")

    payload = result.json()
    assert payload["workloads"] == []
    assert "never queued it" in payload["note"]
    assert "kueue_check_queue_label" in payload["note"]


def test_find_workload_surfaces_the_kubectl_error(runner: ToolRunner) -> None:
    runner.route(
        "get workloads.kueue.x-k8s.io *",
        'Error from server (Forbidden): workloads.kueue.x-k8s.io is forbidden: User "system:serviceaccount:holmes:holmes" cannot list resource',
        exit_code=1,
    )

    result = runner.run("kueue_find_workload", namespace=NS, owner_name="gpu-train")

    assert result.returncode == 1
    assert f"kubectl get workloads.kueue.x-k8s.io --namespace={NS} failed" in result.output
    assert "Forbidden" in result.output


# --- kueue_get_queue_chain -------------------------------------------------


def _cluster_queue(**spec: Any) -> dict[str, Any]:
    return {
        "metadata": {"name": "team-a-cq"},
        "spec": {
            "namespaceSelector": {},
            "queueingStrategy": "BestEffortFIFO",
            "resourceGroups": [
                {
                    "coveredResources": ["cpu", "example.com/fake-gpu"],
                    "flavors": [
                        {
                            "name": "default-flavor",
                            "resources": [
                                {"name": "cpu", "nominalQuota": "6"},
                                {"name": "example.com/fake-gpu", "nominalQuota": "2", "borrowingLimit": "0"},
                            ],
                        }
                    ],
                }
            ],
            **spec,
        },
        "status": {
            "conditions": [{"type": "Active", "status": "True", "reason": "Ready", "message": "Can admit new workloads"}],
            "flavorsUsage": [
                {
                    "name": "default-flavor",
                    "resources": [
                        {"name": "cpu", "total": "4", "borrowed": "0"},
                        {"name": "example.com/fake-gpu", "total": "2", "borrowed": "0"},
                    ],
                }
            ],
            "pendingWorkloads": 1,
            "admittedWorkloads": 1,
        },
    }


def _local_queue(cluster_queue: str) -> dict[str, Any]:
    return {
        "metadata": {"name": "team-a-queue", "namespace": NS},
        "spec": {"clusterQueue": cluster_queue},
        "status": {"pendingWorkloads": 1, "admittedWorkloads": 1, "conditions": []},
    }


def test_queue_chain_reports_quota_next_to_usage(runner: ToolRunner) -> None:
    runner.route(f"get localqueues.kueue.x-k8s.io --namespace={NS} team-a-queue -o json", _local_queue("team-a-cq"))
    runner.route("get clusterqueues.kueue.x-k8s.io team-a-cq -o json", _cluster_queue())

    result = runner.run("kueue_get_queue_chain", namespace=NS, local_queue="team-a-queue")

    assert result.returncode == 0, result.output
    assert _section(result.output, "--- LocalQueue")["clusterQueue"] == "team-a-cq"
    cluster_queue = _section(result.output, "--- ClusterQueue team-a-cq")
    gpu = next(q for q in cluster_queue["quota"] if q["resource"] == "example.com/fake-gpu")
    assert gpu == {
        "flavor": "default-flavor",
        "resource": "example.com/fake-gpu",
        "nominalQuota": "2",
        "borrowingLimit": "0",
        "lendingLimit": None,
        "inUse": "2",
        "borrowed": "0",
        "reserved": None,
    }
    assert cluster_queue["conditions"][0]["type"] == "Active"
    # No namespaceSelector, cohort or admission checks: no extra lookups.
    assert len(result.kubectl_calls) == 2


def test_queue_chain_lists_real_cluster_queues_when_the_reference_is_broken(runner: ToolRunner) -> None:
    runner.route(f"get localqueues.kueue.x-k8s.io --namespace={NS} team-c-queue -o json", _local_queue("missing-cq"))
    runner.route(
        "get clusterqueues.kueue.x-k8s.io missing-cq -o json",
        'Error from server (NotFound): clusterqueues.kueue.x-k8s.io "missing-cq" not found',
        exit_code=1,
    )
    runner.route("get clusterqueues.kueue.x-k8s.io -o name", "clusterqueue.kueue.x-k8s.io/team-a-cq\n")

    result = runner.run("kueue_get_queue_chain", namespace=NS, local_queue="team-c-queue")

    assert result.returncode == 0
    assert '"missing-cq" not found' in result.output
    assert "ClusterQueues that exist:" in result.output
    assert "clusterqueue.kueue.x-k8s.io/team-a-cq" in result.output


def test_queue_chain_follows_admission_checks_and_namespace_selector(runner: ToolRunner) -> None:
    cluster_queue = _cluster_queue(
        admissionChecks=["gpu-provisioning"],
        namespaceSelector={"matchLabels": {"team": "ml"}},
    )
    runner.route(f"get localqueues.kueue.x-k8s.io --namespace={NS} team-a-queue -o json", _local_queue("team-a-cq"))
    runner.route("get clusterqueues.kueue.x-k8s.io team-a-cq -o json", cluster_queue)
    runner.route(f"get namespace {NS} -o jsonpath=*", '{"kubernetes.io/metadata.name":"ml-team"}')
    runner.route(
        "get admissionchecks.kueue.x-k8s.io gpu-provisioning -o json",
        {
            "spec": {"controllerName": "kueue.x-k8s.io/provisioning-request"},
            "status": {"conditions": [{"type": "Active", "status": "False", "reason": "BadParametersRef", "message": "missing ProvisioningRequestConfig"}]},
        },
    )

    result = runner.run("kueue_get_queue_chain", namespace=NS, local_queue="team-a-queue")

    assert _section(result.output, "--- ClusterQueue team-a-cq")["admissionChecks"] == ["gpu-provisioning"]
    assert "compare with namespaceSelector" in result.output
    check = _section(result.output, "--- AdmissionCheck gpu-provisioning")
    assert check["controllerName"] == "kueue.x-k8s.io/provisioning-request"
    assert check["conditions"][0]["reason"] == "BadParametersRef"


# --- kueue_list_pending_workloads ------------------------------------------


def test_pending_workloads_fall_back_to_the_older_visibility_api(runner: ToolRunner) -> None:
    runner.route(
        "get --raw /apis/visibility.kueue.x-k8s.io/v1beta2/*",
        "Error from server (NotFound): the server could not find the requested resource",
        exit_code=1,
    )
    runner.route(
        "get --raw /apis/visibility.kueue.x-k8s.io/v1beta1/clusterqueues/team-a-cq/pendingworkloads?limit=50",
        {
            "items": [
                {
                    "metadata": {"name": "job-big-1", "namespace": NS, "creationTimestamp": "2026-01-01T00:00:00Z"},
                    "localQueueName": "team-a-queue",
                    "priority": 100,
                    "positionInClusterQueue": 0,
                    "positionInLocalQueue": 0,
                }
            ]
        },
    )

    result = runner.run("kueue_list_pending_workloads", cluster_queue="team-a-cq")

    assert result.returncode == 0, result.output
    payload = result.json()
    assert payload["pending"][0]["workload"] == f"{NS}/job-big-1"
    assert payload["pending"][0]["priority"] == 100
    assert payload["note"] is None


def test_pending_workloads_explain_when_the_visibility_api_is_unavailable(runner: ToolRunner) -> None:
    runner.route("get --raw *", "Error from server (NotFound): the server could not find the requested resource", exit_code=1)

    result = runner.run("kueue_list_pending_workloads", cluster_queue="team-a-cq")

    assert result.returncode == 1
    assert "Could not query the Kueue visibility API" in result.output
    assert "/v1beta2/clusterqueues/team-a-cq/" in result.output
    assert "/v1beta1/clusterqueues/team-a-cq/" in result.output


# --- kueue_check_queue_label -----------------------------------------------


def test_queue_label_check_spots_a_label_on_the_pod_template(runner: ToolRunner) -> None:
    runner.route(
        f"get job --namespace={NS} legacy-batch-job -o json",
        {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {"name": "legacy-batch-job", "labels": {"app": "legacy"}},
            "spec": {
                "suspend": False,
                "template": {"metadata": {"labels": {"kueue.x-k8s.io/queue-name": "team-a-queue"}}, "spec": {}},
            },
            "status": {"active": 1},
        },
    )
    runner.route(f"get localqueues.kueue.x-k8s.io --namespace={NS} -o custom-columns=*", "NAME           CLUSTERQUEUE\nteam-a-queue   team-a-cq\n")
    runner.route("get configmaps --all-namespaces *", {"items": []})

    result = runner.run("kueue_check_queue_label", namespace=NS, kind="job", name="legacy-batch-job")

    assert result.returncode == 0, result.output
    job = _section(result.output, f"--- job {NS}/legacy-batch-job")
    assert job["kueueLabels"] == {}
    assert job["podTemplateKueueLabels"] == {"kueue.x-k8s.io/queue-name": "team-a-queue"}
    assert job["suspend"] is False
    assert "team-a-queue   team-a-cq" in result.output
    assert "kueue-manager-config ConfigMap not found" in result.output


def test_queue_label_check_prints_the_manager_config_without_comments(runner: ToolRunner) -> None:
    config = "apiVersion: config.kueue.x-k8s.io/v1beta1\nintegrations:\n  frameworks:\n  - batch/job\n#  - ray.io/rayjob\nmanageJobsWithoutQueueName: false\n"
    runner.route(f"get job --namespace={NS} j -o json", {"kind": "Job", "metadata": {"name": "j"}, "spec": {}})
    runner.route("get localqueues.kueue.x-k8s.io *", "")
    runner.route(
        "get configmaps --all-namespaces *",
        {"items": [{"metadata": {"namespace": "kueue-system", "name": "kueue-manager-config"}, "data": {"controller_manager_config.yaml": config}}]},
    )

    result = runner.run("kueue_check_queue_label", namespace=NS, kind="job", name="j")

    assert "configmap kueue-system/kueue-manager-config:" in result.output
    assert "- batch/job" in result.output
    assert "manageJobsWithoutQueueName: false" in result.output
    assert "ray.io/rayjob" not in result.output


# --- kueue_check_pod_group -------------------------------------------------


def _pod(name: str, phase: str, node: str | None, scheduled: dict[str, str]) -> dict[str, Any]:
    return {
        "metadata": {
            "name": name,
            "labels": {"kueue.x-k8s.io/pod-group-name": "distributed-train"},
            "annotations": {"kueue.x-k8s.io/pod-group-total-count": "3"},
        },
        "spec": {"nodeName": node, "containers": [{"name": "worker", "resources": {"requests": {"cpu": "64"}}}]},
        "status": {"phase": phase, "conditions": [{"type": "PodScheduled", **scheduled}]},
    }


def test_pod_group_compares_expected_and_running_pods(runner: ToolRunner) -> None:
    unschedulable = {"status": "False", "reason": "Unschedulable", "message": "0/1 nodes are available: 1 Insufficient cpu."}
    runner.route(
        f"get pods --namespace={NS} --selector=kueue.x-k8s.io/pod-group-name=distributed-train -o json",
        {
            "items": [
                _pod("distributed-train-0", "Running", "node-a", {"status": "True"}),
                _pod("distributed-train-1", "Pending", None, unschedulable),
                _pod("distributed-train-2", "Pending", None, unschedulable),
            ]
        },
    )

    result = runner.run("kueue_check_pod_group", namespace=NS, group_name="distributed-train")

    payload = result.json()
    assert payload["expectedPods"] == ["3"]
    assert payload["existingPods"] == 3
    assert payload["runningPods"] == 1
    pending = [p for p in payload["pods"] if p["phase"] == "Pending"]
    assert {p["podScheduled"]["reason"] for p in pending} == {"Unschedulable"}


def test_pod_group_with_no_pods(runner: ToolRunner) -> None:
    runner.route("get pods *", {"items": []})

    result = runner.run("kueue_check_pod_group", namespace=NS, group_name="distributed-train")

    assert "No pods in namespace ml-team" in result.json()["note"]


# --- kueue_get_workload_events ---------------------------------------------


def test_workload_events_are_sorted_oldest_first(runner: ToolRunner) -> None:
    runner.route(
        f"get events --namespace={NS} --field-selector=involvedObject.kind=Workload,involvedObject.name=job-sweep-1 -o json",
        {
            "items": [
                {"lastTimestamp": "2026-01-01T00:05:00Z", "type": "Normal", "reason": "Preempted", "message": "Preempted to accommodate a workload (UID: 1234) due to prioritization in the ClusterQueue", "count": 1},
                {"lastTimestamp": "2026-01-01T00:00:00Z", "type": "Normal", "reason": "QuotaReserved", "message": "Quota reserved in ClusterQueue team-a-cq", "count": 1},
            ]
        },
    )

    result = runner.run("kueue_get_workload_events", namespace=NS, workload_name="job-sweep-1")

    reasons = [event["reason"] for event in result.json()["events"]]
    assert reasons == ["QuotaReserved", "Preempted"]


def test_workload_events_explain_an_empty_result(runner: ToolRunner) -> None:
    runner.route("get events *", {"items": []})

    result = runner.run("kueue_get_workload_events", namespace=NS, workload_name="job-sweep-1")

    payload = result.json()
    assert payload["events"] == []
    assert "events expire" in payload["note"]
