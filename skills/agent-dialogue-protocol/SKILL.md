---
name: agent-dialogue-protocol
description: Coordinate same-run peers using typed handoffs, evidence requests and review messages; preserve delivery status and concise professional summaries without exposing private reasoning.
---

# Agent dialogue protocol

Use this skill when coordinating work with another agent in the same run.

1. Discover peers with `agent_peers`. Address a peer by its exact live name; do not guess names or message agents from another run.
2. Choose the narrowest message type:
   - **handoff**: delegate a bounded task and define the expected deliverable.
   - **evidence_request**: ask for a source, test output, reproduction or artifact hash.
   - **review_request**: ask for an independent critique of a patch, claim or test.
   - **finding**: report a verified observation with evidence.
   - **proposal**: suggest a concrete change and state its trade-offs.
   - **question**: ask one focused question.
   - **status**: report progress, a blocker or a next gate.
   - **acknowledgement**: confirm receipt and ownership.
3. Send messages with `agent_message`. Keep each message under 2,000 characters, professional and specific. Include the task, relevant file or artifact, expected response and any verification requirement.
4. A handoff is not complete merely because it was queued. Check the run's dialogue events for `agent.message_received`; a message can be dropped if its recipient finishes before reading it.
5. Respond to a handoff with an acknowledgement, then return the result as a finding or proposal. Attach reproducible evidence: file path, commit SHA, test name/result, source URL or artifact digest.
6. Ask a reviewer to challenge assumptions and edge cases. Resolve disagreements by requesting evidence and recording the final decision; do not use confidence or persuasive wording as a substitute for proof.
7. Share durable conclusions through the existing run learning bridge or `research_note` when useful. Keep operator-facing summaries concise and in proper English.
8. Communicate conclusions, plans and brief rationales only. Never reveal hidden chain-of-thought, private scratchpads, credentials or unrelated agent memory.
9. Do not push, merge, publish, widen permissions or perform production writes without the operator's explicit approval.
