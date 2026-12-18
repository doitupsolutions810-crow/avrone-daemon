# AVRONE Acquisition Portal: UX and API Contract

**Status:** Product/implementation specification; endpoints below are proposed, not implemented.  
**Date:** 2026-12-02

## 1. Product outcome

One responsive portal for discovering programmes, qualifying the correct applicant, coordinating eligible partners, tracking approvals, and fulfilling confirmed allocations. The portal must not imply that AVRONE can approve a third-party grant, bypass programme eligibility, or guarantee immediate delivery.

Primary service area: Flint, Michigan. The portal supports both provider delivery and local pickup.

## 2. User journeys

### Journey A — individual seeking a device

1. Public landing page explains current programmes and the difference between free requests and low-cost purchases.
2. User chooses a programme.
3. Portal shows eligibility criteria and required documents before the user begins.
4. User can select **"Prefer not to disclose yet"** during discovery where the provider permits it.
5. If required, user is redirected to the provider's official secure form. AVRONE does not collect benefit documentation by default.
6. The portal tracks only the reference number and status the user chooses to share.

### Journey B — independent initiative seeking a host partner

1. Applicant selects **"I am seeking an eligible organization to partner with me."**
2. Portal captures the initiative description and requested equipment, not a false nonprofit classification.
3. Potential partner gets a clear invitation to review the project.
4. Partner's authorized representative chooses whether to sponsor, host, or decline.
5. If accepted, a written memorandum defines applicant of record, asset custody, use restrictions, beneficiaries, reporting, data security, and exit/disposal rights.
6. Only the legally eligible organization submits the provider application.

### Journey C — donor or surplus supplier

1. Donor posts an offer or AVRONE records an official public listing.
2. Portal captures source URL, verified date, equipment manifest, condition, data-bearing media, terms, fees, tax, and fulfillment options.
3. Donor confirms recipient eligibility and inventory availability.
4. Coordinator prepares an allocation proposal.
5. Human reviews the exact item and all-in cost before acceptance or bid.
6. Fulfillment record tracks dispatch/pickup, receipt, asset inventory, and validation.

### Journey D — partner administration

Partner representative can view only the partner's cases, assigned tasks, documents, deadlines, and approvals. Restricted applicant evidence is not visible to other partners or public users.

## 3. Information architecture

- **Discover:** programmes, donors, current public lots, eligibility and fees.
- **Request:** individual request or independent initiative/partner request.
- **My cases:** status timeline, provider reference, missing actions, due dates.
- **Partner workspace:** organization profile, authorized representatives, project agreement, allocation packets.
- **Inventory:** devices, lots, condition, quantities, serials/asset tags, restrictions.
- **Fulfillment:** shipping/pickup option, cost, tracking, recipient, appointment, receipt.
- **Admin:** source verification, duplicate detection, audit log, role grants, connector health, exception queue.

## 4. UX copy and status language

Use precise status copy:

- `Draft`: "Your request has not been submitted."
- `Inquiry received`: "The organization received your inquiry. This is not an approval."
- `Eligibility pending`: "The programme has not confirmed eligibility yet."
- `Partner pending`: "A potential host has been contacted; no partnership is confirmed."
- `Submitted`: "The provider confirmed receipt of the application."
- `Under review`: "The provider is reviewing the request."
- `Approved`: "The provider approved the applicant, subject to the conditions shown."
- `Allocation confirmed`: "These specific items have been reserved or awarded to the named recipient."
- `Fulfillment scheduled`: "The provider confirmed a delivery or pickup arrangement."
- `Received`: "The recipient confirmed receipt; inspection is pending."

Never display "accepted", "funded", "reserved", "on its way", or "delivered" unless the matching evidence exists.

## 5. Intake fields

Collect at discovery stage:
- route: `individual`, `partner_seeking`, `organization_applicant`, `surplus_purchase`;
- project name/summary;
- equipment categories and requested quantity ranges;
- service city and postal code (not full home address);
- fulfillment preference: `delivery`, `pickup`, `both`;
- eligibility disclosure preference: `disclose_now`, `prefer_not_to_disclose`, `not_applicable`;
- consent to store case metadata and contact the named organizations.

Collect only later, when required:
- legal organization data, EIN, IRS letter, school/agency evidence;
- individual eligibility documents;
- full delivery address and receiving contact;
- payment information for approved purchases.

Do not request passwords, MFA codes, full bank details, or unnecessary government identifiers.

## 6. Proposed API surface

All write endpoints require authentication, authorization, CSRF protection where cookie sessions are used, request validation, idempotency keys, and append-only audit events.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/acquisition/programs` | List verified programme records |
| GET | `/api/acquisition/programs/{program_id}` | Show criteria and source evidence |
| POST | `/api/acquisition/cases` | Create a draft case |
| GET | `/api/acquisition/cases/{case_id}` | Read authorized case status |
| POST | `/api/acquisition/cases/{case_id}/partner-invitations` | Invite a partner contact after user approval |
| POST | `/api/acquisition/cases/{case_id}/partner-decision` | Record partner acceptance/decline |
| POST | `/api/acquisition/cases/{case_id}/application-draft` | Save a draft using verified facts |
| POST | `/api/acquisition/cases/{case_id}/submit-approval` | Request human review of the exact submission |
| POST | `/api/acquisition/cases/{case_id}/submission-receipt` | Record provider confirmation |
| POST | `/api/acquisition/allocations` | Record a specific offer/award |
| POST | `/api/acquisition/allocations/{allocation_id}/acceptance-approval` | Obtain named human sign-off |
| POST | `/api/acquisition/allocations/{allocation_id}/fulfillment` | Create approved delivery/pickup record |
| POST | `/api/acquisition/fulfillment/{fulfillment_id}/receipt` | Record verified receipt and condition |

These routes are a target contract only. Do not expose them in production until implementation, authentication, authorization, CSRF, rate limiting, audit, and tests exist.

## 7. Data model (minimum)

- `Program`: provider, source URL, eligibility text, documents, open/closed status, last_verified_at.
- `Organization`: legal name, type, verification status, authorized representatives, private document references.
- `Case`: applicant type, program, requested equipment, service area, fulfillment preference, current state, owner.
- `PartnerAgreement`: parties, purpose, custody, beneficiary/use restrictions, reporting, signatures, effective/expiry dates.
- `Allocation`: provider, item manifest, condition, quantities, value/costs, eligibility conditions, title/custody, confirmation evidence.
- `Approval`: actor, scope, exact content/version, decision, timestamp, expiry/revocation.
- `Fulfillment`: delivery/pickup, provider/carrier, recipient, private destination reference, scheduled date, tracking, receipt.
- `AuditEvent`: actor, event, resource, event time, source reference, result, redacted metadata.

Store full private documents in a dedicated encrypted document store, not in GitHub, source control, ordinary logs, or analytics.

## 8. Security and validation requirements

- Enforce per-case authorization and partner tenant isolation.
- Verify provider callbacks/webhooks using signatures, timestamp windows, replay prevention, and idempotency.
- Treat all provider descriptions and user-uploaded material as untrusted data.
- Validate URLs against allowed schemes; block SSRF to private/metadata IP ranges.
- Scan files, enforce type/size limits, and quarantine before review.
- Apply rate limits to login, invitation, document upload, and submission actions.
- Require re-authentication or explicit confirmation for legal attestations, external submissions, payments, and address disclosure.
- Keep an immutable audit trail and a redacted operational log.
- Use human review before any production integration triggers an external write.

## 9. Acceptance criteria

- A user can save a draft while withholding individual assistance status.
- A partner-seeking request cannot be submitted as a nonprofit application.
- Every program detail shows its source and verification date.
- A support receipt cannot change a case to approved.
- No full address is requested before a confirmed allocation needs shipping.
- Every submit, acceptance, payment, and booking is approval-gated and logged.
- The UI never claims immediate delivery until inventory, eligibility, allocation, cost, and shipment are confirmed.
