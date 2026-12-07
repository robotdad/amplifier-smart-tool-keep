`list-intelligence-models` lists the models the model-backed capabilities run on, for the
installed agent providers. It needs no sign-in, so use it to pick a model before you call a
model-backed capability.

```bash
keep list-intelligence-models
```

From Python: `list_intelligence_models()` in `keep.lib`.

`-V` / `--version` prints the version.

## Result

JSON with:

- `models`: one entry per model, with `agent_provider`, `id` (pass it as the model), `label`,
  `reasoning_efforts` (pass one as the reasoning effort), and `vision` (whether it can be
  shown images). Empty when no agent provider is installed.
- `default`: the `agent_provider`, `model`, and `reasoning_effort` a model-backed capability
  runs with when given none.
