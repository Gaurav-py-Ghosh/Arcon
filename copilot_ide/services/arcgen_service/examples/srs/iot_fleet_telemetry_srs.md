# Software Requirements Specification (SRS)
## Project: FleetPulse (Real-Time IoT Fleet Telemetry & Dispatch)

### 1. System Purpose & Domain Context
- **Project Name:** FleetPulseIoT
- **Domain:** Connected Logistics & Real-Time Telematics
- **Actors:** Delivery Vehicle OBCU, Fleet Dispatcher, Mobile Driver App
- **External Systems:** MQTT Ingestion Broker, Kafka Stream Bus, TimescaleDB Telemetry Store, Push Notification Gateway
- **Core Data Objects:** TelemetryFrame, GeofenceZone, EmergencyAlert, VehicleRoute, TripSummary

---

### 2. Functional Requirements (FR)
- **FR-001 (Telemetry Ingestion):** Vehicle onboard units publish GPS coordinates, speed, and engine diagnostics every 2 seconds over persistent MQTT connections.
- **FR-002 (Stream Geofence Evaluation):** Real-time stream processors compare incoming coordinates against active geofence polygons and speed thresholds.
- **FR-003 (Emergency Alert Dispatch):** Geofence breaches or fault codes trigger immediate dispatcher console alerts and mobile push notifications to drivers.
- **FR-004 (Route & Dispatch API):** Dispatchers inspect live fleet map positions and reassign delivery routes via REST/WebSocket APIs.
- **FR-005 (Historical Trip Analytics):** Aggregated daily trip distance, idle time, and fuel metrics are persisted for historical query and reporting.

---

### 3. Non-Functional Requirements & ASRs
- **NFR-001 (Graceful Backpressure):** Ingestion must buffer bursts when downstream alert or analytics workers experience transient slowness.
- **ASR-001 (High Ingestion Throughput):** Sustain 50,000 connected vehicles emitting every 2s (~25,000 messages/sec steady, 75,000/sec burst) (`Throughput / Scale`).
- **ASR-002 (Sub-Second Alert Latency):** Critical geofence breach detection to alert dispatch notification must complete in <= 500ms at p99 (`Latency Budget`).
- **ASR-003 (Fault Tolerance):** Ingestion workers remain stateless and horizontally scalable with >= 99.95% uptime (`Availability / Fault Tolerance`).
- **ASR-004 (Time-Series Cost Efficiency):** High-frequency telemetry frames require partitioned time-series storage with automated 30-day downsampling (`Cost Constraint`).

---

### 4. Technical Constraints (TC)
- **TC-001:** Ingestion protocol must support TLS-secured MQTT v5 with protobuf or compact JSON payloads.
- **TC-002:** Live dashboard updates use WebSocket push rather than short-interval HTTP polling.
