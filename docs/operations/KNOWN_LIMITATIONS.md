# Known limitations

* **Simulated payments only.** No bank, rail or money movement exists, by design.
* **Malware scanning** requires ClamAV. Without it documents are `scan_unavailable`; the development default
  `allow_dev` lets them proceed with a visible flag, and it is refused in production.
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
  live-AI-provider testing. Deployment is out of scope: only a local docker-compose for dependencies is provided.
* Single-node local object storage (integration_core LocalObjectStore).
