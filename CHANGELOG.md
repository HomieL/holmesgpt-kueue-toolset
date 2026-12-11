# Changelog

## 0.1.0

First release.

- `kueue/core` toolset with six read-only tools: `kueue_find_workload`,
  `kueue_get_queue_chain`, `kueue_list_pending_workloads`, `kueue_check_queue_label`,
  `kueue_check_pod_group`, `kueue_get_workload_events`
- RBAC manifest and generated values for the HolmesGPT Helm chart
- Six failure scenarios usable as HolmesGPT LLM evals: insufficient quota,
  misconfigured queue reference, pending admission check, unmanaged Job, pod group
  shortfall, priority preemption
- Offline test suite that runs every tool against a stubbed kubectl
