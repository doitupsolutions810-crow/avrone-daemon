# AVRONE Connector Register

Status: integration plan; no new external account or OAuth grant is implied.

| Service | Current evidence | Proposed use | Minimum access | Human gate |
|---|---|---|---|---|
| GitHub | Connected account has admin/write access to `doitupsolutions810-crow/avrone-daemon` | Versioned specs, issue/PR workflow, CI evidence | Repo-scoped; branch-only changes; no secrets committed | Review and merge PR before production |
| Gmail | Connected; five acquisition inquiries sent | Partner correspondence, ticket acknowledgements, follow-up drafts | Search/read; send only after message-level approval | Explicit approval for each outbound message |
| monday.com | Connected; one active member; no AVRONE/acquisition board found by search | Partner CRM, task pipeline, deadlines, approval status | Dedicated board; minimum team visibility | Preview schema; user confirms workspace and board names before creation |
| Notion | Suggested; connection not confirmed | Knowledge base, partner dossiers, application packet archive | Dedicated workspace/page, least privilege | Wait for user to connect; confirm target page |
| Replit | Search result identified as available but not connected/suggested in this session | Optional hosted prototype, preview environment, managed app runtime | Project-scoped access; no production secrets by default | User connects; review hosting/data plan before deploy |
| Human-I-T / donor portals | Public inquiry route only; no portal account authorization | Eligibility questions, allocation status, inventory availability | Public pages / authorized applicant account only | User signs in and approves every application |
| AllSurplus / GovDeals / MiBid | Public auction sites | Watch lots, calculate total cost, record closing dates | Public read-only until buyer explicitly approves account/bid | User reviews listing, fees, pickup, and bid cap |
| Carrier / fulfillment providers | No connected carrier account confirmed | Quote shipping, schedule delivery, tracking | Quote/read before booking | User approves exact destination, service, price and booking |

## Integration rules
1. Use native connectors when available; avoid duplicate records.
2. Do not create an account in another person's name or bypass identity, age, business, tax, nonprofit, or location checks.
3. OAuth authorization happens on the provider's official consent screen. Never request passwords or paste access tokens into chat.
4. Start read-only. Add write scopes only for a concrete workflow and after account-owner approval.
5. Store integration metadata: provider, account owner, scopes, connected_at, last_verified_at, revocation instructions, and purpose. Never store token values.
6. On failure, report exact provider error and manual next step; never claim integration succeeded.
7. Connector availability is not proof that a provider accepted AVRONE or reserved inventory.
