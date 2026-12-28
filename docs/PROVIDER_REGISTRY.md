# AVRONE provider registry and integration policy

## Purpose

AVRONE exposes one product identity and a provider-neutral orchestration API. External model and tool vendors are optional integrations selected through operator configuration. Their names are used only to identify the actual service being contacted; they are not AVRONE product names and do not imply sponsorship, endorsement or affiliation.

## Provider catalog

`avrone/provider_catalog.json` is the source of truth for the currently supported chat-completions adapters. Each record declares (and exactly one local record is marked as the default):

- a stable, neutral internal provider ID;
- an accurate factual display name;
- the protocol contract;
- whether the target is local, external HTTPS, or an operator-configured endpoint;
- the endpoint and default model identifier;
- the environment-variable name containing an optional credential;
- any protocol-specific request headers.

The catalog stores credential *names*, never credential values. Secrets stay in the operator's environment or secret store. Custom endpoints have no preselected destination. A catalog entry marked external must use HTTPS; cleartext HTTP in checked-in local presets is limited to the named local endpoints. The legacy operator-supplied base-URL override remains supported for compatibility, so operators must use HTTPS for remote targets and reserve cleartext HTTP for a trusted local/private network.

The manifest owns the single default provider; new configurations keep the existing local gateway choice unless the catalog is deliberately changed. The existing `AVRONE_PROVIDER`, `AVRONE_LLM_BASE_URL`, `AVRONE_LLM_MODEL`, `AVRONE_LLM_API_KEY` and fallback configuration remain supported. Explicit operator values continue to override catalog defaults. Provider changes do not alter agent permissions, memory access, Docker isolation or tool authorization.

## Data handling and routing

Local inference remains the default for new deployments where local models are available. External providers must be explicitly selected and configured. Before enabling an external provider, the operator should review that provider's current API terms, privacy policy, retention controls, data-processing terms and model-specific restrictions. Do not send secrets, restricted memory or unrelated agent transcripts to an external provider.

The generic custom endpoint does not receive an OpenClaw-specific session header by default. Add a protocol-specific `session_header` to that endpoint's manifest record only when the selected service requires it. The registry does not claim that providers have identical capabilities, retention policies, availability or licensing. A compatible API shape is an interoperability contract, not an endorsement or claim of equivalence.

## Branding and source provenance

- Use AVRONE's own name, visual identity, interface design and documentation.
- Do not use a third-party mark in an AVRONE product name, logo, tagline or marketing claim.
- Identify a vendor factually only where needed to configure, document or troubleshoot that specific integration.
- Do not copy vendor logos, product artwork, proprietary prompts, documentation text or distinctive UI assets.
- Keep provider SDKs, models, container images, fonts, icons and other imported assets in the third-party inventory and verify their applicable licenses before distribution.
- Preserve upstream notices when redistributing code or assets under licenses that require them.

## Release gates and remaining evidence

The provider registry tests enforce manifest structure, unique IDs, allowed protocols, safe endpoint schemes, credential references, and rejection of secret-bearing static headers. They are not a complete software bill of materials and do not establish ownership of every historical code contribution or binary asset.

Before a public release, generate an SBOM for Python and Node dependencies and container images; attach license and notice evidence for each distributed component; inventory model weights and their terms; and review contributor ownership and source provenance. A missing license must be treated as unresolved, not as permission to copy.
