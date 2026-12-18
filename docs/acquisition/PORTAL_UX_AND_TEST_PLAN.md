# AVRONE Acquisition Portal — UX and Test Plan

**Status:** Draft · **Date:** 2026-12-02

## User journeys
1. **Find equipment:** search verified listings, partner allocations and refurb programs; filter category, quantity, condition, landed cost, location, delivery/pickup and deadline. Display source, verification time, eligibility type and confidence.
2. **Determine applicant:** individual, eligible organization or partner-sponsored project. Individual eligibility defaults to Not disclosed. Organization defaults to Seeking partner. Show documents and responsible applicant. Block partner-only submissions without a verified eligible applicant.
3. **Partner workspace:** invitations opt-in; verify legal entity and authorized representative; record agreement scope/expiry. Partner cannot lend EIN or credentials. Define ownership, custody, beneficiaries, reporting and data security.
4. **Prepare application:** generate only from verified facts; unknown values remain missing; show all fields and disclosures; validate attachments; show applicant/program/destination/terms.
5. **Final approval:** draft and submit are separate. Approval binds exact fields, applicant, attachments, terms and destination; any change invalidates approval. Idempotency prevents duplicate submissions. Save provider receipt. Submitted/Under review is not Approved.
6. **Fulfillment:** confirm allocation/serials; request quote; show shipping, handling, taxes, premium, deadlines and cancellation. Separate approval for costs and address disclosure. Show delivery window only after supplier confirmation; log chain of custody and receipt.

## Interaction rules
- Mobile-first, WCAG 2.2 AA target.
- Progressive disclosure; one decision per screen.
- Persistent states: Research, Draft, Awaiting approval, Submitted, Approved, Fulfillment.
- Never preselect consent, legal certification, benefit eligibility, tax status or paid delivery.
- Redact sensitive fields by default.
- Separate Save draft, Review submission and Submit with approval.
- Visible activity ledger with timestamp, provider and receipt.

## Acceptance tests
1. Not disclosed eligibility permits research and lead saving.
2. No workflow changes Not disclosed to eligible without user evidence/review.
3. Partner-only programs reject individual applicant without verified partner.
4. Partner EIN cannot be copied into AVRONE identity.
5. Missing required documents block submission.
6. Editing any field after approval invalidates approval.
7. Submit without matching approval returns 403.
8. Idempotent repeat does not duplicate submission.
9. Automated receipt maps to Inquiry received/Under review, never Approved.
10. Unconfirmed stock cannot enter Fulfillment confirmed.
11. Delivery requires serviceability, quote, cost approval and authorized destination disclosure.
12. Pickup requires location, appointment, removal deadline and receiving contact.
13. Secrets and sensitive documents are redacted from logs.
14. Every write has actor, timestamp, provider, approval and outcome.
15. Keyboard and screen-reader users can complete search/review/approval without hidden consent defaults.

## Non-goals
No CAPTCHA/MFA/eligibility bypass, no guaranteed free equipment or immediate delivery without supplier confirmation, and no unattended applications, bids, purchases or legal certifications.
