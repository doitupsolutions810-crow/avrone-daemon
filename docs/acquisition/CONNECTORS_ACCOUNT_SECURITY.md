# AVRONE Connector, Account, and Approval Security

**Status:** Proposal / implementation baseline  
**Date:** 2026-12-02

## 1. Verified integration register

| Platform | Current verified state | Appropriate use | Boundaries |
|---|---|---|---|
| GitHub | Connected; admin/write permission verified on `doitupsolutions810-crow/avrone-daemon` | Versioned specifications, review branches, CI evidence | Work on isolated branches; no secrets or applicant evidence in repository; merge only after review |
| Gmail | Connected; five acquisition partnership/eligibility inquiries sent on 2026-12-02 | Partner correspondence, ticket acknowledgements, reply tracking | No automatic follow-ups or disclosure of benefit status/full delivery address without message-level approval |
| monday.com | Connected and harmless read action verified; account has one active member; no AVRONE/acquisition board found by name search | Partner CRM, tasks, deadlines, approval status, asset pipeline | No board was created. Preview schema and confirm workspace/board names before creation |
| Notion | Suggested but connection not confirmed | Knowledge base, partner dossiers, application packet archive | Do not access or write until user connects and target workspace/page is confirmed |
| Replit | Discovered as an available app-building integration; not connected in this session | Optional hosted prototype, preview environment, managed runtime | No account creation, deployment, billing, or production secrets without owner consent |
| Wix / Webflow | Discovered as available website integrations; not connected | Public project site, forms/CMS, hosting | No domain purchase, publication, payment setup, or account creation without owner consent |
| Human-I-T | Gmail ticket 675637 confirms inquiry received and under support review | Eligibility clarification and allocation pathway | Receipt is not individual application approval, partner acceptance, or device allocation |
| External donor/auction portals | Public research only unless individually connected | Official forms, inventory, status, pickup instructions | No credentials, terms acceptance, bids, or purchases without explicit authorization |
| Carrier / fulfillment providers | No connected carrier account confirmed | Quotes, booking, tracking | User approves exact destination, service, price, and booking |

Re-check connector state before each write. Discovery or a suggestion is not a completed connection.

## 2. Account lifecycle

1. Select service. Document why it is needed, data it will hold, cost, and an alternative.
2. Owner-initiated registration. The user creates the account in the provider's official UI, or expressly authorizes a specific registration with a named provider and reviewed profile details.
3. Identity and recovery. User controls email, phone, recovery codes, MFA, and identity verification. Never ask for passwords or one-time codes in chat.
4. OAuth consent. User reviews the provider's consent screen. Request minimum scopes; prefer read-only first.
5. Connection verification. Use a harmless read action, identify connected account, and record only non-secret metadata.
6. Operational enablement. Writes remain approval-gated until exact workspace, board, project, repository, and permitted actions are confirmed.
7. Periodic review. Review scopes, ownership, billing, data retention, external collaborators, and unused connections.
8. Revocation/offboarding. Revoke app access through the provider, rotate affected secrets, export permitted data, and close unused accounts.

## 3. Permission model

| Role | Read | Prepare | Submit / change external state |
|---|---:|---:|---:|
| Public visitor | Public programme info | Public inquiry draft | No |
| Individual applicant | Own case metadata | Own application draft | Explicit approval for each submission |
| Partner representative | Partner records they control | Partner packet and allocation request | Partner signatory approval required |
| AVRONE coordinator | Operational pipeline | Drafts, reviews, reconciliation | Explicit per-action approval |
| AVRONE system administrator | Configuration and audit | Integration configuration | No authority to impersonate applicants or accept legal terms |
| Donor / provider | Its own inventory and decision | Offer and allocation details | Its own allocation decision |

Do not create a service account that impersonates a person, bypasses CAPTCHA, reuses session cookies, scrapes behind authentication, or circumvents donor access controls.

## 4. Secret and sensitive-data handling

- Secrets belong in the deployment platform's secret manager or environment variables; never commit them to Git.
- OAuth refresh tokens must be encrypted at rest, scoped, revocable, and excluded from logs.
- Use HTTPS, secure cookies, CSRF protection, state/nonce validation, short-lived sessions, and MFA for privileged accounts.
- Separate public project data from restricted applicant documents.
- Avoid collecting Social Security numbers, identity scans, income documents, or benefit details unless a specific provider requires them. Prefer direct upload to the provider's portal.
- Apply redaction to tool logs, agent memory, job queues, exceptions, and telemetry.
- Log consent and external actions without storing credentials or sensitive documents.

## 5. Approval gates

- Account registration: named provider, purpose, account owner, exact profile fields, pricing, terms, recovery email, and MFA plan reviewed.
- Connector authorization: owner sees provider consent screen and approves scopes.
- Partner application: exact legal applicant and signatory verified; partner expressly approves content and certifications.
- Allocation acceptance: exact items, quantities, restrictions, fees, title/custody, and delivery/pickup terms reviewed.
- Purchase/bid: exact lot, maximum total cost, premium, tax, freight, and deadline approved.
- Delivery booking: address and recipient shared only after allocation confirmation and explicit approval.

No broad "do everything" instruction overrides provider identity, legal, financial, or consent requirements.

## 6. Failure mitigation

| Failure | Mitigation |
|---|---|
| Account creation blocked or email already used | Stop; show provider error; do not create duplicate accounts |
| OAuth denied/expired | Stop writes; request user reconnect; preserve draft state |
| Insufficient scope | Explain exact missing scope; request only required scope |
| Partner eligibility rejected | Keep AVRONE independent; identify another legitimate host; do not relabel applicant |
| Allocation unavailable | Move case to waitlist; preserve evidence and retry only at provider-allowed cadence |
| Duplicate inquiry/application | De-duplicate by provider + applicant + programme + request reference |
| Shipment cannot be delivered | Offer verified pickup or provider-supported alternate address only after approval |
| Data-bearing devices received | Quarantine until erasure and asset validation are complete |
| Provider response ambiguous | Keep pending; never infer acceptance from an automated receipt |

## 7. Current connected-platform facts

As of 2026-12-02:
- GitHub and Gmail connections were used successfully.
- monday.com connection was confirmed with a harmless account-context read. Account has one active member and no AVRONE/acquisition board was found by search. No monday board or agent was created.
- Notion was suggested but is not confirmed connected.
- Replit, Wix, and Webflow were discovered as possible app/website builders but are not connected.
- Human-I-T ticket 675637 is an acknowledgement of an inquiry only; it is under support review and is not an allocation.
- Five partnership/eligibility inquiries were sent to Connected Futures Initiative, Loyalty Foundation, Human-I-T, Mid-Michigan ReSource Warehouse, and Flint Innovative Solutions.
- No provider has confirmed an equipment allocation, reserved inventory, or delivery.
- All new integrations require provider-side account-owner authorization.
