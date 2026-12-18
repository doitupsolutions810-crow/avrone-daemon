# AVRONE Connector and Account Security Plan

**Status:** Draft · **Date:** 2026-12-02

## Principle
Connections use official provider consent screens and least-privilege OAuth scopes. AVRONE never impersonates an organization, bypasses MFA/CAPTCHA, fabricates eligibility, or uses partner credentials without authorization.

## Connector register
| Provider | Purpose | State | Next step |
|---|---|---|---|
| Gmail | Partner correspondence | Connected; five inquiries sent | Track replies; ask before sending follow-up |
| GitHub | Canonical source control | Connected; write access to avrone-daemon | Feature branch; review before merge |
| monday.com | Acquisition pipeline | Connected | Approve proposed board/workspace before creation |
| Notion | Shared project context | Connected; workspace identity verified | Choose shared context layer or basic setup |
| Wix | Public site/forms/customer workflows | Not connected | Candidate; authorize only after host selection |
| Webflow | CMS/site | Not connected | Candidate; compare |
| Replit | Full-stack prototype/hosting | Not connected | Candidate; inspect pricing and deployment |
| Lovable | Full-stack app generation | Not connected | Candidate; inspect export and hosting |
| AllSurplus/GovDeals/MiBid | Surplus auctions | No supplier account created | Public research only; separate approval for account/bid |
| Human-I-T | Device requests/allocations | Inquiry ticket 675637 | Await eligibility instructions |

## Authentication and roles
- Prefer OAuth 2.0 authorization-code with PKCE.
- Short-lived access tokens; refresh rotation where supported.
- Tokens only in managed secrets; never commit .env or tokens.
- Roles: Viewer, Researcher, Application Preparer, Human Submitter, Finance Approver, Fulfillment Coordinator, Auditor.
- Default read-only scopes. Write scopes only for named workflows.
- Audit every write with approval ID and provider receipt.
- Idempotency keys for application/order submissions where supported.
- No account creation or terms acceptance as a side effect of research.

## Website/account onboarding decisions
Confirm domain/registrar ownership, account owner, budget, public site vs authenticated portal, data classes, hosting region, backups/export, retention/deletion, partner workspaces and roles.
Candidate fit: Replit/Lovable for prototype; Wix for managed site/forms; Webflow for CMS-led public site. No provider is connected or published yet.

## Supplier access
Use supplier-supported APIs, official forms, or user-authorized browser sessions. Respect terms and rate limits. Never probe private inventory, evade account restrictions, or use hidden endpoints. Show applicant identity and eligibility basis before submission.

## Approval receipt
Record request_id, actor_id, approval_id, action_type, provider, target, disclosed fields, terms_version, cost_limit, submitted_at, provider_receipt_id, result and cancellation path. No matching receipt means no external submission.
