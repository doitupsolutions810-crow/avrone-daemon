# AVRONE Connector, Account, and Approval Security

**Status:** Proposal / implementation baseline  
**Date:** 2026-12-02

## 1. Integration register

This register records verified working context, not a promise of production integration.

| Platform | Current state | Appropriate use | Not authorized / not available |
|---|---|---|---|
| GitHub | Connected; write permission verified on `avrone-daemon` | Source control, documentation, review branches, CI | Do not store secrets or private applicant evidence in repository |
| Gmail | Connected; five partner inquiries sent on 2026-12-02 | Partner communications, reply tracking, receipt storage | No automatic replies, personal eligibility disclosure, or delivery-address disclosure |
| monday.com | Suggested; connection not yet confirmed | Partner/asset pipeline, task ownership, due dates, approval board | No board creation or writes until its connection is confirmed |
| Notion | Suggested; connection not yet confirmed | Policy knowledge base, meeting notes, partner records | No workspace/page writes until connection is confirmed |
| Replit | Discovered as an available app-building integration; not connected | Prototype/full-stack portal, preview deployment, auth/database setup | No deployment, billing, secrets, or production account changes without owner consent |
| Wix / Webflow | Discovered as available website platform integrations; not connected | Public project site, forms/CMS, hosting | No domain purchase, publication, payment setup, or account creation without owner consent |
| External donor/auction portals | Public research only unless individually connected | Official forms, inventory, status, pickup instructions | No credential sharing, automated terms acceptance, or bids/purchases |

Re-check connector state before each write. A discovery result or suggestion is not a completed connection.

## 2. Account lifecycle

1. **Select service.** Document why the service is needed, data it will hold, cost, and an alternative.
2. **Owner-initiated registration.** The user creates the account in the provider's official UI, or expressly authorizes a specific registration with a named provider and reviewed profile details.
3. **Identity and recovery.** User controls email, phone, recovery codes, MFA, and identity-verification steps. Never ask the user to paste passwords or one-time codes into chat.
4. **OAuth consent.** User reviews the provider's consent screen. Request the minimum scopes needed; prefer read-only first.
5. **Connection verification.** Use a harmless read action, identify the connected account, and record only non-secret metadata.
6. **Operational enablement.** Writes remain approval-gated until the exact workspace, board, project, repository, and permitted actions are confirmed.
7. **Periodic review.** Review scopes, ownership, billing, data-retention, external collaborators, and unused connections.
8. **Revocation/offboarding.** Revoke app access through the provider, rotate affected secrets, export permitted data, and close unused accounts.

## 3. Permission model

| Role | Read | Prepare | Submit / change external state |
|---|---:|---:|---:|
| Public visitor | Public programme info | Public inquiry draft | No |
| Individual applicant | Own case metadata | Own application draft | Explicit approval for each submission |
| Partner representative | Partner records they control | Partner packet and allocation request | Partner signatory approval required |
| AVRONE coordinator | Operational pipeline | Drafts, reviews, reconciliation | Explicit per-action approval |
| AVRONE system administrator | Configuration and audit | Integration configuration | No authority to impersonate applicants or accept legal terms |
| Donor / provider | Its own inventory and decision | Offer and allocation details | Its own allocation decision |

Do not create a service account that impersonates a person, bypasses CAPTCHA, reuses session cookies, scrapes behind authentication, or circumvents a donor's access controls.

## 4. Secret and sensitive-data handling

- Secrets belong in the deployment platform's secret manager or environment variables; never commit them to Git.
- OAuth refresh tokens must be encrypted at rest, scoped, revocable, and excluded from logs.
- Use HTTPS, secure cookies, CSRF protection, state/nonce validation, short-lived sessions, and MFA for privileged accounts.
- Separate public project data from restricted applicant documents.
- Avoid collecting Social Security numbers, full identity scans, income documents, or benefit details unless a specific provider requires them. Prefer direct upload to the provider's portal.
- Use a redaction layer for tool logs, agent memory, job queues, exceptions, and telemetry.
- Log consent and external actions without storing the credential or sensitive document itself.

## 5. Approval gates

- **Account registration:** named provider, purpose, account owner, exact profile fields, pricing, terms, recovery email, and MFA plan reviewed.
- **Connector authorization:** owner sees provider's consent screen and approves scopes.
- **Partner application:** exact legal applicant and signatory verified; partner expressly approves content and certifications.
- **Allocation acceptance:** exact items, quantities, restrictions, fees, title/custody, and delivery/pickup terms reviewed.
- **Purchase/bid:** exact lot, maximum total cost, premium, tax, freight, and deadline approved.
- **Delivery booking:** address and recipient shared only after allocation confirmation and explicit approval.

No broad or one-time "do everything" instruction overrides provider-specific identity, legal, financial, or consent requirements.

## 6. Failure mitigation

| Failure | Mitigation |
|---|---|
| Account creation blocked or email already used | Stop; show provider error; do not create duplicate accounts |
| OAuth denied/expired | Stop writes; request user reconnect; preserve draft state |
| Insufficient scope | Explain exact missing scope; request only required scope |
| Partner eligibility rejected | Keep AVRONE independent; identify another legitimate host; do not relabel the applicant |
| Allocation unavailable | Move case to waitlist; preserve evidence and retry only at the provider's allowed cadence |
| Duplicate inquiry/application | De-duplicate by provider + applicant + programme + request reference |
| Shipment cannot be delivered | Offer verified pickup or alternate provider-supported address only after approval |
| Data-bearing devices received | Quarantine until erasure and asset validation are complete |
| Provider response ambiguous | Keep status as pending; never infer acceptance from an automated receipt |

## 7. Current connected-platform facts

As of 2026-12-02, GitHub and Gmail were used successfully. monday.com and Notion were offered for connection but are not yet confirmed connected. Replit, Wix, and Webflow were discovered as possible app/website builders but are not connected. All new integrations require the account owner's provider-side authorization.
