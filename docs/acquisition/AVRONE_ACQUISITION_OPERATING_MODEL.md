# AVRONE Acquisition Operating Model

**Status:** Proposal / implementation baseline  
**Date:** 2026-12-02  
**Repository:** Canonical AVRONE runtime  
**Scope:** Donated, free, refurbished, surplus, and low-cost technology acquisition for the Flint, Michigan service area.

## 1. Operating principles

1. **Correct applicant of record.** Every application identifies the real applicant: an individual, a registered organization, or an authorized public-sector/school partner. AVRONE must not borrow or imply another party's tax status, EIN, eligibility, or legal identity.
2. **No eligibility invention.** Individual benefit/income status remains undisclosed until the selected program requires it and the applicant chooses to provide it through the provider's official secure form.
3. **Partner control is substantive.** A host organization must independently agree to the project, control assets where required, and sign a written agreement covering permitted use, end beneficiaries, custody, recordkeeping, data protection, and disposition.
4. **No platform bypass.** Account registration, OAuth grants, identity checks, terms acceptance, partner attestations, and submissions occur only through official provider flows with the account owner's informed authorization.
5. **Human approval for consequential actions.** No account creation, legal certification, application submission, financial commitment, bid, order, or shipping booking is performed by an agent without explicit authorization for that specific action.
6. **Evidence before claims.** A lead is not an allocation; an inquiry receipt is not application acceptance; approval is not a reserved item; a reserved item is not shipped.
7. **Privacy by minimization.** Use Flint, Michigan and postal code for initial delivery feasibility. Collect a full destination address only at the shipment stage, in the provider's official secure flow, after consent.

## 2. Applicant pathways

### A. Individual pathway

- The individual is the applicant and supplies only the information the program actually requires.
- Eligibility disclosure is optional during discovery unless the program requires it to proceed.
- Any benefit or income documentation is submitted directly to the program's official secure channel, not added to public repository files, general email drafts, issue trackers, or AVRONE logs.
- AVRONE records only the minimum status metadata needed to coordinate: program, request reference, dates, status, and user-approved next action.

### B. Eligible organization pathway

- The registered school/nonprofit/public agency is the applicant of record.
- AVRONE is described truthfully as an independent technology initiative seeking a partnership.
- The host's authorized representative approves the project, application content, asset custody, beneficiary criteria, and reports.
- The agreement must state whether equipment is owned by the host, transferred to AVRONE, loaned, or distributed to end users. No ownership transfer is assumed.

### C. Public auction / commercial purchase pathway

- The real purchaser creates and uses the auction account.
- Each lot gets an all-in cost worksheet: hammer price, buyer premium, sales tax, platform fees, freight, pickup, storage, testing, missing accessories, and disposal.
- Bids and purchases are disabled in the workflow until a named human approves the exact lot and maximum all-in spend.
- Condition, title, data-bearing media, removal deadline, and location must be checked on the official lot page.

## 3. Pipeline states

Use explicit state transitions. Each transition stores actor, timestamp, evidence URL/reference, and an audit reason.

| State | Meaning | Required gate |
|---|---|---|
| `LEAD` | Program, donor, partner, or lot identified | Source URL recorded |
| `VERIFIED_OPPORTUNITY` | Official source and current terms checked | Inventory/eligibility date stamped |
| `ELIGIBILITY_PENDING` | Applicant or partner type not yet confirmed | Required fields listed |
| `PARTNER_IDENTIFIED` | Potential host identified | No eligibility claim yet |
| `PARTNER_CONFIRMED` | Host accepted project in writing | Legal identity and scope verified privately |
| `APPLICATION_DRAFT` | Truthful application prepared | Supporting facts and missing fields flagged |
| `AWAITING_HUMAN_APPROVAL` | Submission-ready packet presented | Exact applicant, recipient, content, and terms reviewed |
| `SUBMITTED` | Official provider confirms receipt | Receipt/reference stored |
| `UNDER_REVIEW` | Provider is reviewing | No acceptance implied |
| `APPROVED_CONDITIONAL` | Program approval, conditions outstanding | Conditions recorded |
| `ALLOCATION_CONFIRMED` | Exact equipment reserved or awarded | Item/quantity/condition and ownership terms confirmed |
| `FULFILLMENT_READY` | Delivery/pickup can be booked | Cost, destination, contact, and schedule approved |
| `IN_TRANSIT` | Provider/carrier has dispatched | Tracking or dispatch evidence |
| `RECEIVED` | Custody transferred | Receipt, count, serials, visible condition |
| `SANITIZED_AND_VALIDATED` | Devices processed for safe use | Erasure/condition evidence |
| `DEPLOYED` | Equipment assigned to approved use | Asset register and custodian |
| `CLOSED` | Case complete | Outcome and audit record |
| `WAITLISTED`, `REJECTED`, `CANCELLED`, `DISPUTED` | Exception states | Reason and next action recorded |

## 4. Direct-delivery readiness gate

A request may be labelled **on-demand eligible** only when every check is true:

- The provider confirms actual available inventory (not merely a general donation program).
- The recipient/applicant is approved by the provider.
- Any partner agreement and restrictions are signed by the actual authorized parties.
- The exact item, count, condition, included accessories, warranty, and ownership terms are known.
- Delivery to the service area or a confirmed pickup slot is offered.
- All fees and costs are disclosed and approved.
- A human confirms the final delivery destination and shares it only through the provider's official secure channel.
- A named recipient is available to receive and inventory the shipment.

Otherwise show **request recorded / allocation not yet confirmed**, never "delivering now."

## 5. Minimum evidence package

Keep public and non-sensitive project materials separate from restricted eligibility records.

### Public project packet
- Project description and community purpose.
- Equipment categories and requested quantities.
- Use, maintenance, and asset-tracking plan.
- Data security and device sanitization plan.
- Delivery/pickup capability statement for Flint, Michigan.
- Named organization/partner only after it has agreed in writing.

### Partner-controlled restricted packet
- Organization legal name and authorized representative.
- EIN / IRS determination or school/public-agency evidence only where the provider requires it.
- Partner authorization and written agreement.
- Beneficiary criteria and distribution records.
- Insurance, safeguarding, or financial documents only when required by the specific program.

### Individual-only restricted packet
- The exact documentation requested by the chosen program.
- Submit directly to that program; do not store copies in GitHub or general AVRONE logs.

## 6. Current operational facts to preserve

- Individual assistance eligibility: intentionally undisclosed.
- Organizational route: seek an eligible partner; AVRONE's tax/nonprofit status is not represented.
- Fulfillment preference: delivery and local pickup.
- Service area: Flint, Michigan; do not expose a residential street address during general inquiries.
- Human-I-T ticket acknowledgement means only that a support inquiry was received and is under review. It is not approval or an allocation.
- No current donation allocation should be recorded as accepted unless a provider confirms the item and recipient in writing.

## 7. Audit and change control

Every external action gets an immutable event with:
- actor and account/provider;
- action and stated purpose;
- exact content or a hash/reference where restricted;
- approval record;
- provider receipt/reference;
- timestamp and outcome.

Do not log credentials, OAuth access tokens, full identity documents, benefit evidence, or full residential addresses. Revoke connector access when no longer needed. Keep failed and rejected attempts visible without rewriting history.
