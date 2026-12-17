# Project 1 core usage

Dependency (backend/pyproject.toml, locked in backend/uv.lock):

```
integration-core[jsonschema] @ git+https://github.com/GaurikMehrotra/enterprise-integration-data-migration-platform.git@c23148c61aff33a4009547b9cee65df643ce299a#subdirectory=packages/integration_core
```

`ap_agent.main` and the worker assert `integration_core.API_VERSION == "1"` at startup and refuse to start otherwise.
Only names documented in Project 1's `PACKAGE_API.md` are imported. No source is copied or vendored, and Project 1 was
not modified.

| Module | Names used | Where |
|---|---|---|
| `integration_core` | `TenantContext`, `tenant_scope`, `Principal`, `ResourceRef`, `RoleMatrixAuthorizer`, `require`, `AccessDenied`, `get_correlation_id`, `set_correlation_id`, `content_hash`, `MalformedRecordError`, `SecurityViolation`, `RetryPolicy`, `retry_async`, `TransientError`, `PermanentError`, `RateLimitedError`, `Cursor`, `RecordState` | deps, rbac, services, worker |
| `integration_core.context` | `get_tenant_context` | adapters |
| `integration_core.observability` | `configure_json_logging`, `AuditEvent` | main, worker, audit sink adapter |
| `integration_core.storage` | `ObjectStore` (protocol implemented by the S3 adapter), `LocalObjectStore` | document storage |
| `integration_core.security` | `redact`, `CredentialRef`, `FernetEncryptionProvider`, `credential_fingerprint`, `derive_fernet_key`, `dump_credential_secret`, `parse_credential` | credentials adapter, AI gateway, intake |
| `integration_core.webhooks` | `verify_signature`, `parse_event` | webhook intake (`X-EIP-Signature`) |
| `integration_core.connectors` | `TargetConnector`, `ConnectorSpec`, `ConnectorKind`, `Capability`, `ConnectorRuntime`, `HealthReport`, `HealthStatus`, `TargetRecord`, `WriteResult` | `ProcurementTarget`, `FinanceSimulatorTarget` |
| `integration_core.connectors.builtin` | `CsvSourceConfig`, `CsvSourceConnector` | supplier / PO / goods-receipt import |
| `integration_core.mapping` | `MappingSpec` | procurement import mappings |
| `integration_core.sync` | `PipelineConfig`, `RecordProcessor`, `ReconciliationLedger`, `ConflictPolicy`, `DeadLetter`, `RecordState`, `RetryPolicy`, `make_idempotency_key`, `retry_async` | procurement sync, payment submit |
| `integration_core.errors` | `IntegrationError`, `PermanentError`, `TransientError` | connectors |

## Project 2 adapters implementing Project 1 interfaces
* `adapters/audit.py` – PostgreSQL audit sink (hash-chained, RLS-scoped) for `AuditEvent`.
* `adapters/credentials.py` – `DbCredentialResolver` (encrypted credentials table) for `CredentialRef`.
* `adapters/stores.py` – durable replay guard (webhooks), reconciliation ledger, cursor and dead-letter stores in PostgreSQL.
* `services/procurement_sync.py` – `ProcurementTarget` (writes suppliers / POs / receipts).
* `services/payments.py` – `FinanceSimulatorTarget` (simulated finance system). Payment logic lives only in Project 2;
  nothing payment-related was added to integration-core.

## Requirements noted for Project 1 (not implemented there)
* A documented public export of `configure_json_logging` at the package top level would be convenient (it is
  documented under `integration_core.observability`, which is what Project 2 uses).
* `parse_event` enforces a 1 MiB body limit; webhook invoice payloads above that must use the upload API instead.
