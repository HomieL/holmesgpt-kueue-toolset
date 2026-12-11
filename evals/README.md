# Eval scenarios

Each directory reproduces one way a Kueue workload gets stuck, in the fixture format of
HolmesGPT's LLM eval runner:

| File | Purpose |
|---|---|
| `manifest.yaml` | Namespace, ResourceFlavor, ClusterQueue, LocalQueue and the workload |
| `test_case.yaml` | `user_prompt` for Holmes, `expected_output` the grader checks, `before_test` / `after_test` setup and teardown |
| `toolsets.yaml` | Enables `kubernetes/core` and `kueue/core` for the run |

`before_test` installs Kueue v0.19.0 if the cluster has none (and refuses to reuse a
different version), applies the manifest, and waits until Kueue has put the workload
in the state the scenario needs, for example `QuotaReserved=False`. Setup fails
early if that state is never reached, so a broken scenario never reaches the LLM.

Every scenario lives in its own `app-<number>` namespace and prefixes its
cluster-scoped objects the same way, so several can run in parallel.

The prompts describe the symptom only ("stuck in Pending"). Names in the manifests are
neutral, so the model has to find the cause with the tools rather than guess it from
the name of an object.

## Reproduce a scenario by hand

```bash
python scripts/scenario.py up 290     # or: make scenario-up S=290
holmes ask -t toolset/kueue.yaml "<user_prompt from test_case.yaml>"
python scripts/scenario.py down 290
```

## Run as HolmesGPT evals

The eval runner lives in the HolmesGPT repository. Copy the scenarios into its fixture
directory, and the toolset into its built-in toolsets so `kueue/core` resolves:

```bash
HOLMES=/path/to/holmesgpt
cp -r evals/29*_kueue_* "$HOLMES/tests/llm/fixtures/test_ask_holmes/"
cp toolset/kueue.yaml "$HOLMES/holmes/plugins/toolsets/kueue.yaml"

cd "$HOLMES"
poetry run pytest tests/llm -k kueue --no-cov
```

The runner needs a kubeconfig that points at a disposable cluster and an LLM API key.
See HolmesGPT's eval documentation for model selection and grading options. If the
numbers collide with fixtures that already exist there, renumber the directories and
the `app-<number>` namespaces together.
