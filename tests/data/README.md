# tests/data

## `sim_mcp_catalogue.json`: a reconstructed baseline, not the original file

Read by `tests/test_simulation_catalogue_intact.py`, which checks that the original 11-tool simulation MCP server
(`dataops-diagnostics`) was not changed by the Ecommerce work. It compares each tool's description, read-only hint,
destructive hint, input schema and output schema.

**This file is a reconstruction.** The original snapshot was never committed. The test arrived in commit `4bdc867`
without it, so the test failed with `FileNotFoundError` from that commit on. The original could not be recovered:
it is not in any branch, the Git history, unreachable objects, the reflog, local backups or archives.

### How it was reconstructed

The test's docstring says the original "was generated from the unmodified code before the Ecommerce changes".
The reconstruction uses that method:

- **Source commit:** `c0799f2` (2026-10-21, "Enhance DataOps incident investigation and governance dashboards"). It is
  the parent of `4bdc867`, the first commit containing any Ecommerce code, and it already has all 11 tools.
- **Procedure:** `python -m scripts.reconstruct_sim_mcp_catalogue`. It exports `c0799f2` with `git archive`, then
  lists that commit's tools through the official MCP client in an isolated interpreter, so the current checkout is
  never imported.
- **Pins:** `mcp==2.3.0` and `pydantic==2.14.1`, the same at `c0799f2` and at the time of reconstruction.

### Verification (2026-12-07)

- **Reproduced byte for byte** from `c0799f2` and from the then-current `phase-7-current-state` HEAD (`4961296`), on
  Python 3.10 and 3.12, in two independent environments. All outputs are identical: sha256
  `089e1593bb5c57134d493e632b5f685374fe07c5fa86c10f254b6dae230b9623`.
- **Matched by the test's own logic:** the integrity test's `_live()` run against the `c0799f2` tree gives exactly
  these 11 tools and fields.
- **Still detects change:** altering one tool's description, read-only hint or input schema in the snapshot makes
  the test fail.
- **Content:** 11 tools, all read-only (`read_only_hint: true`) and non-destructive (`destructive_hint: false`).

### What this does and does not establish

It establishes the baseline as the catalogue of the last pre-Ecommerce commit, and shows the current server still
matches it. It cannot show that the lost original was identical: if that file was generated from an uncommitted local
state that differed from `c0799f2`, the difference is unknowable. The repository owner accepted the reconstruction as
the new documented baseline on 2026-12-07.

To check the committed file against a fresh reconstruction:

```
python -m scripts.reconstruct_sim_mcp_catalogue --check
```

`--check` compares the canonical form byte for byte: UTF-8 without BOM, `indent=2`, keys sorted at every level, LF
line endings on every platform, one final newline. On a mismatch it says whether the difference is line endings only,
other formatting only, or catalogue content (naming the tools and fields).

Correction, 2026-12-07: the first version of the script wrote its output in text mode. On Windows that turned every
`\n` into `\r\n`, so `--check` reported a difference there even though the content was identical: 1,657 extra
carriage returns, one per line. The script now writes bytes. The fixture was not changed. A tool-by-tool comparison
with the `c0799f2` code confirmed all 11 tools match on all five compared fields.

Do not regenerate it from the current code to make a failing test pass. A failure means the simulation server
changed, and that change needs review.
