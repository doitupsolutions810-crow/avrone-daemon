---
name: agent-dialogue-protocol
description: Coordinate live same-run agents with typed handoffs, evidence requests, review requests and auditable findings.
---

# Agent dialogue protocol

Use this protocol when more than one agent is active in the same AVRONE run.

1. Discover recipients using `agent_peers`. Only address an exact peer name returned for the current run. Peer discovery intentionally exposes role and parent/depth metadata, not prompts, private scratchpads or task text.
2. Send concise, actionable messages using `agent_message`. Choose the closest message category: handoff, evidence request, review request, finding, proposal, question, status update, or acknowledgement.
3. Keep each message under 2,000 characters. Include the requested artifact or evidence, relevant file, expected response and verification criterion.
4. A queued message is not proof of receipt. Check run dialogue events for the actual received event; messages that arrive after a peer finishes are recorded as dropped.
5. Never attempt cross-run delivery, infer a peer name, or use this channel to request private reasoning. A peer may refuse the message if it is no longer active, the inbox is full or the message category is invalid.
6. Preserve provenance. Treat a peer's finding as a claim until the relevant artifact, tool result or test independently supports it. Do not overwrite another agent's evidence with a paraphrase.
