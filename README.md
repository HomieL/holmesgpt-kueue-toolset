# holmesgpt-kueue-toolset

A [HolmesGPT](https://github.com/HolmesGPT/holmesgpt) toolset that diagnoses why a
[Kueue](https://kueue.sigs.k8s.io)-managed batch or ML workload is not running.

| | |
|---|---|
| **Engineering** | GPU and batch workload scheduling · quota and cohort borrowing · admission control · Kubernetes troubleshooting for an AI agent · read-only RBAC · reproducible failure scenarios |
| **Verified** | Every LLM-supplied parameter of every tool is tested with 8 injection payloads; all 48 are rejected before `kubectl` runs ([tests](tests/test_tool_behavior.py)). Six failure scenarios reproduce on a kind cluster with Kueue v0.19 ([evals/](evals/)). |
| **Run it** | [Install](#install) · [local cluster](#try-it-on-a-local-cluster) · tests: `make test` (no cluster or LLM needed) |
| **Upstream** | Proposed to HolmesGPT in [PR #2375](https://github.com/HolmesGPT/holmesgpt/pull/2375). It was not reviewed by a maintainer and was closed as stale in December 2026; the toolset is used from this repo. |

A Job that Kueue holds back looks like any other Pending Job: it is suspended, or its
pods are gated, and nothing useful shows up in pod events. The actual reason sits in
Kueue's own objects, spread over the `Workload`, its `LocalQueue`, the `ClusterQueue`
and that queue's cohort, admission checks and pending queue. This toolset gives
HolmesGPT six read-only tools that collect the relevant fields from those objects in
one call each, plus instructions for reading Kueue's status conditions in the right
order.

## What it can find

| Symptom | Root cause it identifies | Evidence it cites |
|---|---|---|
| Job stays suspended | Request exceeds the ClusterQueue's quota, either permanently or because the quota is in use | `QuotaReserved=False` message, quota vs. usage per flavor, what is queued ahead |
| Job stays suspended | LocalQueue points at a ClusterQueue that does not exist or is inactive | The broken reference and the ClusterQueues that do exist |
| Quota reserved, never admitted | An admission check is still `Pending` or `Rejected` | The check's state, its controller and whether it is `Active` |
| Job runs normally outside Kueue, or never starts | Kueue never created a Workload: missing or misplaced `queue-name` label, integration disabled | Labels on the object and its pod template, the manager's `integrations` config |
| Some pods of a group never start | Pod group short of its expected count, or pods unschedulable after admission | Expected vs. existing vs. running pods, scheduling gates, `PodScheduled` reason |
| Job was running, now pending again | Evicted: preempted by higher priority work, `PodsReadyTimeout`, stopped queue | `Evicted` reason and message, workload event timeline |

## Tools

| Tool | Reads |
|---|---|
| `kueue_find_workload` | The Workload(s) for a Job, JobSet, RayJob, PyTorchJob, pod group, ...: conditions, admission checks, assigned flavors, requeue state, eviction history |
| `kueue_get_queue_chain` | LocalQueue → ClusterQueue: activity, quota per flavor next to usage and borrowing, namespace selector vs. namespace labels, cohort members that borrow, admission checks |
| `kueue_list_pending_workloads` | The ClusterQueue's pending workloads in admission order (Kueue visibility API) |
| `kueue_check_queue_label` | Why an object has no Workload: Kueue labels on the object and its pod template, suspend state, LocalQueues in the namespace, manager integration config |
| `kueue_check_pod_group` | A pod group's expected and actual pods, with phase, node, scheduling gates and requests |
| `kueue_get_workload_events` | Events recorded on a Workload, oldest first |

All tools run `kubectl get` and `jq` only. Every parameter is validated as a
Kubernetes object name before it reaches the shell (see [Security](#security)).

## Requirements

- HolmesGPT with custom YAML toolset support (CLI or Helm chart)
- `kubectl` and `jq` on the machine or in the image where Holmes runs (the official
  Holmes image ships both)
- Kueue installed in the cluster. Developed and tested against Kueue v0.19; the
  pending-workload tool needs the visibility API, available since v0.9

## Install

### HolmesGPT CLI

Pass the toolset file for a single run:

```bash
git clone https://github.com/HomieL/holmesgpt-kueue-toolset.git
holmes ask -t holmesgpt-kueue-toolset/toolset/kueue.yaml \
  "Why is the Job gpu-train in namespace ml-team stuck Pending?"
```

or load it every time from `~/.holmes/config.yaml`:

```yaml
custom_toolsets:
  - /path/to/holmesgpt-kueue-toolset/toolset/kueue.yaml
```

Run `holmes toolset list` to confirm `kueue/core` is enabled. If it is not, one of its
prerequisites failed: Kueue is not installed, or your kubeconfig user cannot list
`workloads.kueue.x-k8s.io`.

### Helm (Holmes running in the cluster)

[`deploy/helm-values.yaml`](deploy/helm-values.yaml) holds the toolset and the RBAC
rules it needs, in the shape the Holmes chart expects:

```bash
helm upgrade --install holmes robusta/holmes -f deploy/helm-values.yaml -f your-values.yaml
```

With the Robusta chart, put the same keys under `holmes:` in `generated_values.yaml`.
The file is generated from `toolset/kueue.yaml` and `deploy/rbac.yaml`; don't edit it
by hand.

### RBAC

If Holmes runs under a service account that the chart does not manage, apply
[`deploy/rbac.yaml`](deploy/rbac.yaml) after changing the subject at the bottom. It
grants `get`/`list` on Kueue objects, pods, events, namespaces and configmaps, `get`
on the job kinds Kueue integrates with, and nothing else.

## Try it on a local cluster

Each scenario in [`evals/`](evals/) reproduces one failure mode on a real cluster. A
kind cluster is enough; the setup installs Kueue v0.19.0 if it is missing.

```bash
make cluster            # kind cluster "kueue-demo"
make scenarios          # list the scenarios
make scenario-up S=290  # Job asking for more GPUs than its ClusterQueue has
holmes ask -t toolset/kueue.yaml \
  "Job 'gpu-train' in namespace 'app-290' has been stuck in Pending for over 20 minutes. What is the root cause?"
make scenario-down S=290
```

| Scenario | Failure |
|---|---|
| `290_kueue_insufficient_quota` | Request larger than the ClusterQueue's quota |
| `291_kueue_queue_misconfigured` | LocalQueue references a ClusterQueue that does not exist |
| `292_kueue_admission_check_pending` | Quota reserved, admission check never passes |
| `293_kueue_pod_not_managed` | Job never picked up by Kueue |
| `294_kueue_podgroup_count_mismatch` | Pod group admitted, most of its pods unschedulable |
| `295_kueue_preempted_by_priority` | Running workload preempted by a higher priority one |

The same directories are HolmesGPT LLM evals. [`evals/README.md`](evals/README.md)
explains how to run them with HolmesGPT's eval runner.

## Development

```bash
make install   # .venv with pytest, PyYAML, Jinja2, yamllint
make test      # offline tests, no cluster or LLM needed (requires bash and jq)
make lint      # yamllint, plus a check that deploy/helm-values.yaml is current
```

The tests render each tool script exactly as HolmesGPT does (`os.path.expandvars`,
then Jinja2 with `shlex.quote`d parameters) and run it with bash against
[`tests/stubs/kubectl`](tests/stubs/kubectl), a stub that returns canned API
responses. They cover:

- the JSON each tool produces for real-world Kueue objects (quota exhausted,
  broken queue reference, admission check down, unmanaged Job, short pod group,
  preemption)
- error paths: kubectl failures are reported with the exact command that ran
- injection attempts on every parameter of every tool, which must be rejected
  before `kubectl` is called
- consistency between the toolset, the RBAC rules, the Helm values and the
  eval scenarios

After changing `toolset/kueue.yaml` or `deploy/rbac.yaml`, run `make helm-values`.

## Security

- Read-only: the tools only run `kubectl get`; the RBAC rules only grant `get`
  and `list`. Tests enforce both.
- Parameters come from the LLM and are untrusted. HolmesGPT shell-quotes them;
  each script then assigns them once to a `KQ_`-prefixed variable, checks it
  against the Kubernetes object-name pattern, and uses it only in double quotes.
- The `KQ_` prefix keeps HolmesGPT's environment-variable expansion of the script
  from replacing the scripts' own variables.
- Output is bounded: pending workloads and events are capped at 50 entries, and
  the manager config at 100 lines.

## Repository layout

```text
toolset/kueue.yaml           the toolset
deploy/rbac.yaml             ClusterRole + binding for Holmes' service account
deploy/helm-values.yaml      generated values for the Holmes Helm chart
evals/                       failure scenarios, in HolmesGPT eval format
scripts/render_helm_values.py
scripts/scenario.py          run a scenario's setup/teardown on the current cluster
tests/                       offline test suite
```

## License

[Apache License 2.0](LICENSE)
