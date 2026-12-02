# AVRONE Acquisition Portal Foundation

This folder defines the compliant operating model and implementation baseline for the AVRONE technology-acquisition workflow.

## Documents

- [Acquisition operating model](AVRONE_ACQUISITION_OPERATING_MODEL.md) — correct applicant of record, partner controls, approval states, evidence, and direct-delivery readiness.
- [Connector and account security](CONNECTORS_ACCOUNT_SECURITY.md) — connected-platform register, user-controlled registration/OAuth, least privilege, secret handling, and failure mitigation.
- [Portal UX and API contract](PORTAL_UX_API_CONTRACT.md) — applicant/partner/donor journeys, status language, information architecture, proposed endpoints, data model, security and acceptance criteria.
- [Discovery intake JSON Schema](../../schemas/acquisition-intake.schema.json) — structured intake that intentionally excludes credentials, individual benefit evidence, payment data, and full street addresses.
- [Current partner pipeline](CURRENT_PARTNER_PIPELINE.md) — dated inquiry log, Human-I-T ticket acknowledgement, and evidence-based next steps.

## Current case constraints

- Individual assistance eligibility is withheld during discovery.
- AVRONE is an independent initiative seeking an eligible organizational partner; it does not represent itself as a tax-exempt nonprofit or school.
- Delivery and local pickup are both acceptable.
- Flint, Michigan is the service area.
- Provider receipts, approvals, allocations, fulfillment bookings, and deliveries are distinct states.

## Implementation status

These files are a proposal and implementation baseline. They do not create provider accounts, submit third-party applications, implement production endpoints, approve eligibility, reserve equipment, or book delivery. Those actions require the appropriate account owner's authorization and provider confirmation.
