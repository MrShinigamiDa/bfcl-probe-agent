# Vendored BFCL

- Source: https://github.com/ShishirPatil/gorilla/tree/main/berkeley-function-call-leaderboard
- Downloaded manually into this folder (2026-12-04) from upstream HEAD:
  commit 6ea57973c7a6097fd7c5915698c54c17c5b1b6c8 (2026-03-23,
  "[BFCL] Request to add MiniCPM-SALA to the leaderboard (#1315)"), which is also the latest
  commit touching berkeley-function-call-leaderboard/.
- License: Apache-2.0 (see upstream repository).
- Content hash used by this project: see corpus/build/manifest.json -> corpus_version.

Rules
- Files here are never edited. Prompt-injection test documents live in eval/fixtures/.
- Installed with `pip install --no-deps -e vendor/bfcl`.
- BFCL's runtime folders (result/, score/, .file_locks/) are redirected to data/bfcl_runtime
  via BFCL_PROJECT_ROOT (set in src/bfcl_probe/config.py).
