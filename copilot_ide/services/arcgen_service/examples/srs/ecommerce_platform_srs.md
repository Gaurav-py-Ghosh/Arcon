# Software Requirements Specification (SRS)
## Project: EcommercePlatform (Clean Architecture Checkout & Order Service)

### 1. System Purpose & Domain Context
- **Project Name:** EcommercePlatform
- **Domain:** Digital Retail / Order & Payment Processing
- **Actors:** Customer, Merchant Operations, Risk Engine
- **External Systems:** Stripe Payment API, FraudGuard HTTP API, PostgreSQL Database, Kafka Event Bus
- **Core Data Objects:** Order, OrderItem, PaymentTransaction, FraudScore, InventoryReservation, AuditEvent

---

### 2. Functional Requirements (FR)
- **FR-001 (Order Placement & Workflow Orchestration):** The system shall expose REST API endpoints under Presentation (`order_routes`, `controllers`) for customers to submit order placement requests and retrieve order details by order ID.
- **FR-002 (Authentication Middleware Enforcement):** All API routes shall enforce bearer-token authentication via Presentation `AuthMiddleware` before delegating to Application use-case services.
- **FR-003 (Application Order Orchestration):** Application `OrderService` and `InventoryService` shall construct `Order` and `OrderItem` domain entities, calculate pricing and taxes via pure Domain rules (`OrderCalculator`, `PaymentRule`), persist orders through abstract repository interfaces, charge payments, and emit `order.created` domain events.
- **FR-004 (Pure Domain Pricing & Fraud Evaluation):** Domain models and services (`Order`, `OrderCalculator`, `PaymentRule`, `FraudChecker`) shall evaluate subtotal, tax, payment eligibility, and transaction risk strictly inside the Domain layer without directly importing database drivers or external HTTP clients.
- **FR-005 (Payment & Event Infrastructure Adapters):** Infrastructure adapters (`DatabaseConnection`, `StripeClient`, `KafkaProducer`, `AuditLogger`) shall encapsulate PostgreSQL queries, Stripe charges, Kafka event publishing, and structured audit logging.
- **FR-006 (Process Composition Entrypoint):** A thin startup Composition Root (`main.py`) shall wire Infrastructure adapters into Application services and launch the FastAPI HTTP server.

---

### 3. Non-Functional Requirements (NFR)
- **NFR-001 (Maintainability & Strict Layer Separation):** Dependencies across Python modules must obey unidirectional Clean Architecture boundaries (`Presentation -> Application -> Domain`, `Application -> Domain`, `Infrastructure -> Domain`) with zero dependency cycles.
- **NFR-002 (Testability via Dependency Inversion):** Domain logic (`FraudChecker`, `OrderCalculator`) and Presentation routes (`order_routes`) must remain unit-testable in isolation without live database sockets or outbound HTTP calls.
- **NFR-003 (Auditability):** Every completed order and payment charge shall produce an immutable record via `AuditLogger` and an asynchronous `order.created` Kafka event.

---

### 4. Architecturally Significant Requirements (ASRs)
- **ASR-001 (Data Consistency & Payment Integrity):** Financial order placement and payment authorization require strong transactional consistency and idempotency guarantees with zero duplicate charges (`Data Consistency Model`).
- **ASR-002 (Checkout Latency Budget):** API order creation and status lookups must maintain p95 latency <= 200ms (`Latency Budget`).
- **ASR-003 (Throughput & Event Decoupling):** Order lifecycle side effects (notifications, downstream fulfillment, fraud telemetry) must publish asynchronously to Kafka at >= 1,000 events/s without blocking HTTP request threads (`Throughput / Scale`).
- **ASR-004 (Security & Boundary Enforcement):** External payment credentials (`StripeClient`), raw SQL persistence (`DatabaseConnection`), and authentication token checks (`AuthMiddleware`) must remain strictly isolated behind adapter/middleware boundaries (`Security / Compliance`).

---

### 5. Technical Constraints (TC)
- **TC-001:** Backend services are implemented in Python using FastAPI (`uvicorn`) with modular monolith packaging (`presentation/`, `application/`, `domain/`, `infrastructure/`).
- **TC-002:** Domain modules (`domain/*`) must have zero imports from `infrastructure/*`, `presentation/*`, or third-party transport SDKs (`requests`, `psycopg2`).
- **TC-003:** Presentation modules (`presentation/*`) must invoke `application/*` use cases and must never import `infrastructure/database` directly.
