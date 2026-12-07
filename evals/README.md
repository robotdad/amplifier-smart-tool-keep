# Repeatable Keep evaluations

Synthetic Markdown fixtures and qrels.json define positive matches and explicit negative
coverage queries. Every run creates and removes its own library/cache/state; no real
library or browser profile is touched.

```bash
uv run python evals/run_eval.py
```

This zero-credential baseline scores deterministic retrieval against exact relevant
item sets. It does not score a model.

```bash
uv run python evals/run_eval.py --offline-fixture
```

This additionally exercises enrich/find/find-frames through a clearly labelled scripted
Intelligence double. It generates a real red/green/blue MP4 with ffmpeg, inspects actual
extracted pixels, verifies green matches, and rejects a nonexistent node graph. This
qualifies harness wiring and negative-gap handling, not provider quality.

```bash
uv run python evals/run_eval.py --smart --model PROVIDER/MODEL
```

This makes real model calls through the installed amplifier-agent extra using configured
provider credentials. Select an exact vision-capable model returned by provider discovery.
It scores citation item sets, negative gaps, summary sentence count/preferred vocabulary,
original preservation, and synthetic visual matches. Defaults resolve through Keep's
configured economical model and low reasoning effort when --model is omitted.

The runner emits one JSON report and exits non-zero if any assertion fails. Preserve
stdout externally when comparing model runs. Live results vary; human review of captured
summaries, tag usefulness and aesthetic visual intent is still required. A green synthetic
fixture pass is not proof of arbitrary real-world visual accuracy or authenticated access.