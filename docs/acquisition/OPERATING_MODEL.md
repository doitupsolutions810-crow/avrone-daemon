# AVRONE Acquisition, Partner and Fulfillment Operating Model

**Status:** Draft · **Date:** 2026-12-02 · **Canonical runtime:** avrone-daemon · **Branch:** feat/avrone-acquisition-portal-20261202

## Purpose
A lawful, auditable workflow to discover technology opportunities, qualify the correct applicant, obtain partner approvals, track allocations, and coordinate delivery or pickup in Flint, Michigan. It does not bypass supplier eligibility, authentication, consent, identity checks, legal terms, or payment controls. No immediate delivery is promised without supplier-confirmed stock and fulfillment capacity.

## Confirmed profile
- Individual assistance eligibility: intentionally undisclosed; do not infer or certify.
- Organization: seeking an eligible partner; do not represent AVRONE as nonprofit, school, public agency, or tax-exempt.
- Fulfillment: delivery and local pickup.
- Equipment: laptops, desktops, servers, switches, routers, phones, tablets, CPUs, GPUs, RAM, SSDs, peripherals, mixed electronics.
- Search region: Flint, Michigan. Do not disclose residential street address without explicit approval.
- Five partnership inquiries sent 2026-12-02. No allocation confirmed.
- Human-I-T ticket 675637 is a receipt/review acknowledgement only.

## Lifecycle
DISCOVERED → VERIFIED → ELIGIBILITY_REVIEW → PARTNER_NEEDED / PARTNER_CONFIRMED → APPLICATION_DRAFT → AWAITING_USER_APPROVAL → SUBMITTED → UNDER_REVIEW → APPROVED → ALLOCATED → FULFILLMENT_CONFIRMED → DELIVERED / PICKED_UP → CLOSED.
Alternative terminal states: DECLINED, WITHDRAWN, EXPIRED.
Never label an inquiry as an application, an auto-receipt as approval, or a program description as live stock.

## Eligibility and partner rules
- Individual eligibility fields remain NOT_DISCLOSED until the user chooses to provide information.
- For organization-only programs, the named eligible legal entity must apply and accept restrictions. A partner's tax status cannot be borrowed or used as a pass-through without written program approval.
- A partner agreement must define applicant/owner, project purpose, beneficiaries, title/custody, permitted use, redistribution limits, asset tracking, data sanitization, security, maintenance, loss/theft, reporting and final disposition.
- Auction account creation, bids, fees, taxes, inspection, removal, transport and payment are distinct approval steps.

## Approval gates
Require explicit user review immediately before account creation/OAuth scope grant; application or legal declaration submission; disclosure of personal data, benefit evidence, EIN/tax status or residential address; accepting terms/signing; bidding, ordering, paying, booking paid delivery or authorizing pickup; publishing public content or inviting external users.
The system may research, prepare truthful drafts, validate completeness and show final review. It must not activate the final submit/accept/pay/bid control without approval for that exact action.

## Fulfillment
READY_TO_FULFILL requires supplier-confirmed item/quantity, regional serviceability, confirmed delivery/pickup window and fees, verified recipient/partner authority, and user approval of costs and address disclosure. “Immediate” is supplier-dependent, never an AVRONE promise. If delivery is unavailable, offer pickup or waitlist only when confirmed by supplier.

## Security
Use official OAuth/delegated authorization; never request passwords or bypass MFA/CAPTCHA. Store tokens in a secret manager, never repository/Notion/logs. Minimum scopes; separate read from write/submit. Log actor, timestamp, provider, target, approval and result. Redact secrets and sensitive personal information. Do not retain benefit documents unless required and explicitly approved. Require supplier-authorized sanitization for storage devices and retain certificates where available.

## Integrations
- GitHub: canonical source control; changes on reviewed feature branches.
- Gmail: correspondence/receipts; send only within explicit scope.
- monday.com: operational pipeline; board creation requires schema/workspace approval.
- Notion: shared durable context; user must choose setup level and approve private guide destination.
- Wix/Webflow/Replit/Lovable: candidate hosts, not connected; choose after domain ownership, pricing, data handling, export and auth review.
- AllSurplus/GovDeals/MiBid/Human-I-T: independent supplier platforms; use official APIs/forms/authorized browser flows only.

## Measures
Verified opportunities/week; eligible vs partner-only leads; inquiry response time; approval rate/reasons; equipment units by category; landed cost per usable device; time to fulfillment; failure/return rate; sanitization and chain-of-custody completion.

## Current state and next actions
- Five organizational inquiries sent; no equipment award confirmed.
- Human-I-T ticket 675637: received and under support review.
- Weekly Flint Hardware Watch enabled for Monday 2026-12-07, America/Detroit. Two overlapping pipeline automations also exist; do not add another duplicate.
- No supplier account created, bid placed, purchase or delivery order made.
1. Await replies; 2. identify a named local host; 3. review Human-I-T instructions; 4. verify auction fees/inspection/removal; 5. approve selected operating workspace and host before external account creation.
