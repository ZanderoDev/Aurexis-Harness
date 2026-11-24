# Aurexis Harness — experimental reliability baseline

This is a working fork of Aurexis-Harness, not a measured competition winner.
The earlier `solve()` remains in `serve.py` for comparison; the server entrypoint
runs `solve_harness()` / `runtime.solve()`. `prompt.py` supplies the actual system
instructions. The historical `Pengetahuan.md` and earlier module docstrings are
NOT validation results for this harness.

## Backend and secrets

- Model: `gpt-6.1-sol`
- Local OpenAI-compatible gateway: `http://127.0.0.1:1100/v1`; pass it with
  `--model-base-url` so the kit rewrites the host address for Docker.
- Credentials: store outside the bundle (mode 0600) and pass via `--env-file`.
- This is **local-only** under current PLE rules. Official submission requires
  the declared sponsored `google-cloud/<id>` model and regenerated artifacts.
- Offline unit tests make no model calls. Explicit live integration checks use the configured API.

## What changed

- Bounded observation/action loop (default 60 turns), rather than three repair rounds.
- Empty turns (3), repeated identical observations (4), consecutive all-failed action turns (8),
  and repeated audit failures (6 total or 3 identical) stop a stalled run; time and output-token limits apply.
- `high` reasoning explicitly requested in `submission.yaml` for the current router configuration.
- Smaller manifest/catalog previews; full manifest remains in the task container.
- Stable instruction prefix and observed cache usage logging, not promised savings.
- Dropped SSE streams and length-truncated model responses cannot execute partial actions.
- Limited 400-parameter adaptations; transient-error retry backoff retained.
- MCP `isError` results are failures; no special filename/tool detection for kit tasks.
- Completion requires regular, nonempty deliverable files, archive integrity, a
  complete declared requirement audit and unchanged artifact hashes across the audit.
- Grader/test/reference/artifact directories are excluded from automatic indexing.

## Multimodal input and progress safeguards

`view_image` reads files through the task protocol, never through a host path. PNG,
JPEG, WebP, GIF (first frame), TIFF and BMP are decoded locally; PDF pages are
rasterized with PDFium. `page` is 1-based for PDFs. `crop` is an integer
`[left, top, right, bottom]` box in the returned `source_size` pixels; PDF metadata
includes its raster DPI. `max_side` defaults to 2400 (64–4096 allowed).

At most four images and 8 MB of encoded data URLs are retained per model call, and
at most `MAX_CROPS_PER_PAGE` (default 8) crops per source/page are permitted per session
(crops overlapping >85% IoU with a prior crop on the same page are rejected).
Inputs are bounded to the protocol's 10 MB and 40 million decoded pixels. Images
are sent as image parts, not as base64 text; only source/crop/hash metadata enters
history and logs. The queue is released after delivery. `read_file` on supported
images/PDFs and MCP image results use the same bounded path. Re-open a source or
crop when needed again; persist observed values and their source in `state_patch`.

The progress guard tracks content `sha256` hashes of deliverable files (falling back
to `workdir` files when `deliverable_paths` is not yet declared) rather than `mtime_ns`,
maintains seen-state signatures to catch oscillations, and caps how many model-authored
soft/visual resets (`STALL_MAX_SOFT_RESETS=4`, `STALL_MAX_VISUAL_RESETS=4`) may reset
stagnation without verified output-content or checklist-completion progress. It warns
after `STALL_WARN_TURNS` (6) and stops after `STALL_STOP_TURNS` (12) or
`STALL_REPEAT_STOP_TURNS` (4) repeated observations. Audit failures are additionally
bounded by `MAX_FAILED_AUDITS` (6) and `MAX_IDENTICAL_AUDIT_FAILURES` (3).
Unfinished/cancelled/error outcomes are explicitly labelled `INCOMPLETE`; the
existing integrity and audit-pass conditions still control verified completion.

After changing source or effort, use a new sequential runner `--state-dir` rather
than resuming an old source fingerprint. Preserve old runs for comparison.

## Verification limitations

The requirement register and independent audit script are model-authored. A
passing audit is **conditional evidence**, not a guarantee of complete requirements,
physical correctness, or grader acceptance. Hash checks detect lasting artifact
changes during an audit; they do not sandbox the script. Existing engineering
kernels have not undergone a comprehensive numerical validation in this fork.
No probabilistic co-failure estimates or automatic checksum-based repairs are used.
`view_image` now sends bounded image/PDF-page pixels to the model, including crops and
MCP image outputs. This enables inspection, not guaranteed interpretation of dense drawings.

The output-token ceiling is a between-call stop, not a strict dollar spending cap.
Actual cost depends on router pricing, retries, input tokens, cache TTL and gateway
support. Timed-out HTTP worker threads may live until their socket call returns;
the asyncio deadline does not forcibly terminate an underlying thread.

## Offline tests

```bash
cd Aurexis-Harness
python3 -m unittest discover -s tests -v
```

## Local checks (API calls and Docker; require explicit run approval)

```bash
cd <path/to/ple>
uv run python -m kit check <path/to/Aurexis-Harness> \
  --env-file <path/to/local.env> --rebuild --cancel-test

uv run python eval/run.py <path/to/Aurexis-Harness> \
  --env-file <path/to/local.env> --trials 1
```

For file/readiness checks, put the harness in its own Git repository and commit
the desired files before running kit. Do not commit local.env or API keys.
The earlier `README-LOCAL.md` describes the original Pecutopus backend, not the configured backend.

## Research basis (official sources, read 2026-11-18)

- [Opus 5.5 prompting](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-5)
  recommends starting at medium effort, measuring quality/cost, broad relevant
  discovery for multi-app workflows, and bounded continuations for early stops.
- [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)
  describes explicit static-prefix breakpoints, 5-minute and 1-hour TTLs, and usage
  fields for measuring actual cache hits. Native-provider pricing is not router pricing.
- PLE `docs/models.md` permits explicit lower reasoning effort and describes
  gateway restrictions. Provider-hosted tools and external search are not allowed
  during benchmark task execution; research here is development-time only.

## Evaluation plan before claims of improvement

1. Docker smoke/MCP/cancel checks against the configured router.
2. A small, preselected diverse dev subset; inspect missing files, false completion,
   schema errors, runtime, token counts and audit coverage before aggregate score.
3. Paired baseline/updated harness runs on the same task snapshot, model and effort. Compare
   score, gate failures, cost and wall time. Keep judge configuration fixed.
4. Ablate medium vs high effort, turn budget and audit overhead. Do not tune every
   parameter on the full 29-task set and call it hidden-test generalization.
5. Add numerical property/regression tests for kernels and domain-specific checks
   guided by observed failures. Regrade artifacts through the official evaluator.
