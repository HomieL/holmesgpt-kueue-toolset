# Contributing

Issues and pull requests are welcome, especially reports of Kueue failure modes the
toolset misdiagnoses. For those, the most useful thing to include is the
`kubectl get workload -o yaml` output of the stuck workload, with names redacted as
needed.

## Workflow

```bash
make install
make check        # yamllint, Helm values freshness, tests
```

1. Change `toolset/kueue.yaml` and/or `deploy/rbac.yaml`.
2. Run `make helm-values` to regenerate `deploy/helm-values.yaml`.
3. Add or update tests in `tests/`. A new tool needs behavior tests in
   `tests/test_tool_behavior.py` with stubbed `kubectl` responses; the injection and
   static checks pick it up automatically.
4. A new failure mode should come with a scenario in `evals/` (see
   [evals/README.md](evals/README.md)) and be verified on a real cluster with
   `make scenario-up`.

## Rules for tool scripts

The static tests enforce these; they exist because tool parameters come from an LLM.

- Read-only: `kubectl get` only.
- A parameter appears in the script exactly once, as `KQ_NAME={{ param }}` on a line
  of its own. Validate it against `KQ_NAME_RE` immediately and only use it quoted:
  `"$KQ_NAME"`.
- Prefix every shell variable with `KQ_`. HolmesGPT expands environment variables in
  the script before running it, and the prefix keeps that from clobbering ours.
- On failure, print the exact command that ran and the error kubectl returned. The
  model uses that text to correct itself.
- Bound the output. Select the fields that matter with jq instead of dumping whole
  objects, and cap list lengths.
