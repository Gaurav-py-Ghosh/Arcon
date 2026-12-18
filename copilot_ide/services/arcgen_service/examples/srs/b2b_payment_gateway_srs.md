# Software Requirements Specification (SRS)
## Project: B2B Settlement Gateway (ACID Enterprise Payment Engine)

### 1. System Purpose & Domain Context
- **Project Name:** B2BSettlementGateway
- **Domain:** Institutional FinTech / High-Integrity Settlement
- **Actors:** Corporate Treasury Client, Compliance Officer, Clearing Bank
- **External Systems:** Fedwire / ACH Clearing Network, KMS HSM Vault, PostgreSQL Double-Entry Ledger, Audit SIEM
- **Core Data Objects:** SettlementBatch, LedgerEntry, IdempotencyRecord, ComplianceHold, WireInstruction

---

### 2. Functional Requirements (FR)
- **FR-001 (API Ingress & Idempotent Submission):** Clients submit multi-currency ACH and wire settlement batches over authenticated mTLS REST APIs with mandatory client `Idempotency-Key` headers.
- **FR-002 (Validation & Compliance Screening):** Before ledger mutation, incoming batches pass schema validation, dual-control limits, and sanctions/compliance rules.
- **FR-003 (Double-Entry Ledger Posting):** Every settlement records balanced debit and credit rows in an immutable double-entry ledger inside a single database transaction.
- **FR-004 (Reconciliation Worker):** Background reconciliation periodically matches internal ledger postings against bank clearing statements and flags discrepancies.
- **FR-005 (Immutable Regulatory Audit Trail):** All state transitions emit cryptographically chained audit records retained for 7 years.

---

### 3. Non-Functional Requirements & ASRs
- **NFR-001 (Modifiability):** Core accounting rules and ledger invariants are isolated from external bank transport protocols.
- **ASR-001 (Strict ACID Consistency):** Settlement execution guarantees strict serializable ACID transactions with zero balance drift or phantom debits (`Data Consistency Model`, target = `0 balance discrepancies`).
- **ASR-002 (High Availability):** Multi-AZ active-standby failover delivers >= 99.99% availability during banking hours (`Availability / Fault Tolerance`).
- **ASR-003 (Security & PCI-DSS Compliance):** Mutual TLS, HSM-backed payload signing, field-level PII encryption, and role-based approval workflows (`Security / Compliance`).
- **ASR-004 (Latency SLA):** Synchronous pre-validation and ledger commit complete in <= 350ms at p99 for batches up to 500 instructions (`Latency Budget`).

---

### 4. Technical Constraints (TC)
- **TC-001:** Double-entry ledger requires relational ACID storage (PostgreSQL) — eventual-consistency NoSQL stores are prohibited for balance mutations.
- **TC-002:** Bank clearing adapters must be swappable behind domain ports without altering accounting business rules.
