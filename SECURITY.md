# Local security model

ReguLens is a single-user demonstration. Only run it on a trusted machine and trusted files. Do not expose MongoDB, the API or the web app to a public network. Loopback binding, Host validation and cross-origin restrictions do not authenticate local users. The local database stores extracted text and queries.

## Release review

The launcher uses loopback ports 3000, 8000 and 27187. Keep Compose host bindings on loopback. The browser API accepts local frontend origins. API documentation can make same-origin requests. Non-browser clients on the device can use the API without credentials.

The API limits upload requests to 32 MiB including form fields, other write requests to 1 MiB, and search or ask inputs to 4,096 characters. The web uploader allows 31 MiB for a file. These byte limits cannot bound OCR work or decompressed image sizes. Review large inputs before ingestion.

The release checks included npm audit, pip check, pip-audit, Bandit and a tracked-file credential pattern check. The npm audit found no remaining advisories in the updated lockfile. The Python scan still reported **CVE-2026-137940** in Pillow 13.0.0. The advisory listed no fixed version at scan time. The project does not directly use the affected ImageMath arithmetic. Avoid untrusted images and repeat the scan when updating dependencies. Static analysis also reported low-severity warnings including fallback exception handling, test assertions and random sampling.

Keep credentials in ignored environment files. External model providers may receive queries and document text. Exclude the runtime directory, local uploads, private documents, access tokens, audit exports and database backups from public submissions.

For a shared installation, require authentication and authorization on every operation, isolate file processing, set CPU and memory budgets, use encrypted transport and authenticated storage, and establish query retention and deletion procedures. Report security issues privately to the repository owner without posting credentials or private documents.
