# Known limitations

* **Simulated payments only.** No bank, rail or money movement exists, by design.
* **Malware scanning** requires ClamAV. Without it documents are `scan_unavailable`; the development default
  `allow_dev` lets them proceed with a visible flag, and it is refused in production. The hosted free-tier demo
  (`AP_ENVIRONMENT=demo`) has no scanner, because ClamAV needs more memory than a free instance has: it uses the same
  flagged bypass, so every uploaded document there shows "scan unavailable" and is never reported as scanned.
* **Demo AI mode** is deterministic. The evaluation's AI arm equals the baseline in demo mode, and the report states
  this. Live provider quality has not been measured in this repository.
* **OCR**: on the scanned demo invoice (N) Tesseract reads the letterhead supplier name partially ("Northwind" instead
  of "Northwind Office Products"); the supplier is still resolved through the tax id, and the field is flagged.
* **Expected extra exceptions in the full scenario set** (shared master data across scenarios): C and E also show
  quantity findings because A consumed PO-1001; D is byte-identical to B so it also carries B's findings; H also shows
  insufficient_received_quantity; I also shows missing_po and low_extraction_confidence.
* **Webhook intake** body limit is 1 MiB (integration_core `parse_event`); use the upload API for larger files.
* **Tax checks** are tenant-configured rules only. Not legal or tax advice.
* **No automatic FX conversion**; finance dashboards group totals by currency.
* Automated tests cover the backend (pytest unit + API integration suite) and the frontend (typecheck, production
  build, Playwright end-to-end script); see LOCAL_SETUP.md. There is no CI pipeline and no load, penetration or
  live-AI-provider testing. The Gemini provider is tested against a stubbed SDK only.
* **Hosted demo** (docs/operations/DEPLOYMENT.md): free tiers sleep when idle, so the first request after a pause
  takes up to about a minute (Render wakes the service, Neon resumes the database). The worker runs inside the API
  process there, so queued jobs wait while the service sleeps and resume when it wakes. The Docker image was built
  and run locally (Tesseract OCR in the container, in-process worker, readiness checks); the Render, Neon, Supabase
  and Vercel setup itself has not been exercised from this repository.
* The demo organization's users share a published demo password. On a public deployment anyone can sign in and change
  demo data; reseed to reset it (DEPLOYMENT.md).
* Object storage is either local files (integration_core LocalObjectStore, development) or one S3-compatible bucket
  (Supabase Storage, R2, S3).
