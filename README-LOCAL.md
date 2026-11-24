# Aurexis Harness — local Pecutopus test

Versi ini untuk pengujian lokal memakai Claude Opus 5.5 melalui endpoint Pecutopus.
Tidak memakai Vertex AI. Jangan memasukkan API key ke repository atau ZIP.

## Prasyarat

- Docker dengan daemon/networking aktif
- uv
- API key Pecutopus

## Check

Dari repository PLE (`/root/ple` atau clone lokal):

```bash
export MODEL_API_KEY='ISI_KEY_PECUTOPUS_DI_TERMINAL'
uv run python -m kit check /path/ke/Aurexis-Harness-local \
  --model-base-url https://api.pecutopus.web.id/v1 \
  --rebuild \
  --cancel-test
```

`MODEL_API_KEY` hanya environment lokal dan tidak disimpan ke entry.

## Run dev set

```bash
export MODEL_API_KEY='ISI_KEY_PECUTOPUS_DI_TERMINAL'
uv run python eval/run.py /path/ke/Aurexis-Harness-local \
  --model-base-url https://api.pecutopus.web.id/v1
```

Hasil akan ditulis ke `artifacts/`. Entry ini **local-only** dan tidak valid untuk submission kompetisi Google karena memakai `openai-compatible`.
