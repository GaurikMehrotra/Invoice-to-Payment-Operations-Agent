# Document extraction

1. **Intake** – upload, simulated mailbox (.eml drop folder) or signed webhook. Content type and size are checked; the
   original is stored unchanged with its SHA-256.
2. **Malware scan** – ClamAV (clamd INSTREAM) when `AP_SCANNER=clamav`. Without a scanner the status is
   `unavailable` (never `clean`). `AP_SCAN_UNAVAILABLE_POLICY=allow_dev` is a development-only bypass, flagged on the
   invoice and refused in production; `block` holds the document.
3. **Normalization** – PDFs with a text layer: pdfplumber words with bounding boxes. Pages without text (scans,
   images): rendered with pypdfium2 and read by **Tesseract OCR** (pytesseract), with word boxes and confidence. Page
   images are stored for the document viewer.
4. **Extraction** – the configured provider returns schema-constrained fields with evidence line refs; with the demo
   provider a deterministic rules extractor (`rules.py`) is used and labelled. Values are verified against the cited
   text; unverifiable values get low confidence and a review flag.
5. **Persistence** – extraction run, fields (value, confidence, evidence refs, page, bbox), and an immutable invoice
   version. Human corrections are recorded as immutable correction rows and create a new version.

The UI highlights the evidence box on the page image for each field.
