# AVRONE release compliance gates

**Status: NOT CLEARED FOR GENERAL DISTRIBUTION**  
Snapshot reviewed: 2026-12-28  
Scope: `doitupsolutions810-crow/avrone-daemon`

This document is a provenance and release checklist, not legal advice, an SPDX declaration, or a statement that every component is infringing or non-infringing. A green test suite does not establish copyright, trademark, patent, or distribution rights.

## Findings verified in the repository snapshot

| Area | Observed state | Release implication |
|---|---|---|
| Project license | No root `LICENSE`, `LICENSE.md`, or `NOTICE` found; `pyproject.toml` has no project license field. `THIRD_PARTY_NOTICES.md` now exists as an integration disclosure, but it explicitly is not a complete dependency, asset, model or source-provenance inventory. | Do not describe this repository as open source or grant redistribution rights until the rights holder selects a license and confirms contributor authority. |
| Python dependencies | `pyproject.toml` declares version ranges (FastAPI, Uvicorn, HTTPX, pytest, Pillow, zxing-cpp, PostHog, redis-iris, setuptools). | No resolved dependency lock or reproducible third-party license inventory is checked in. Exact transitive versions and licenses remain unverified. |
| Container / OS packages | `Dockerfile` uses the mutable `python:3.12-slim` tag and installs Debian packages through an unpinned apt repository. | Pin image digests and capture package versions before producing a reproducible release SBOM. |
| UI / visual assets | The repository tree scan found no common standalone image or font files (PNG, JPEG, SVG, WebP, WOFF, TTF, OTF). | This does not assess inline CSS/SVG, HTML/JS components, copied layouts, screenshots, or assets bundled by dependencies. Record provenance for those before release. |
| Model / data assets | The runtime supports OpenClaw, xAI, OpenAI, OpenRouter and Ollama-compatible endpoints; model artifacts can be fetched at runtime. | Record the exact model name, publisher, version/digest, model-card URL, license and any dataset terms for every distributed or recommended model. |
| Legacy integration | The companion-agent repository slug, `integrations/grok-bot/` path, old bridge names and existing agent IDs are retained for compatibility. | Treat these only as technical identifiers. New product copy must stay provider-neutral. |

## Mandatory release gates

- [ ] Rights holder selects an established project license and confirms authority over all included first-party contributions. Do not assume MIT, Apache-2.0, or any other license.
- [ ] Review contributor history and any copied, imported, generated, or externally supplied source. Record source URL, commit/version, author, license, modifications and permission evidence.
- [ ] Resolve and lock every direct and transitive Python dependency; capture license identifiers and required notices.
- [ ] Pin every container base image by immutable digest and record all OS package versions and licenses.
- [ ] Generate a reproducible SPDX or CycloneDX SBOM for the application, Python dependencies, OS packages and container layers; retain it with each release artifact.
- [ ] Inventory inline UI/CSS/SVG, icons, fonts, screenshots, examples, documentation snippets, templates and other non-code assets with source/provenance and license.
- [ ] Record model and dataset provenance, model-card/license terms, acceptable-use constraints and any required attribution.
- [ ] Keep vendor names only where they accurately identify a real provider, endpoint, model or protocol. Do not copy logos, proprietary visual systems, product descriptions, or imply endorsement/affiliation.
- [ ] Include required third-party notices and source attributions in both the repository and packaged distributions.
- [ ] Have a qualified rights holder or counsel review unresolved ownership, trademark and licensing questions before public distribution.

## Provider naming rule

Provider IDs, official API endpoints, model IDs and compatibility headers may be required for interoperability. Keep those values in the provider registry or connector layer. Do not use a vendor's branded product as AVRONE's identity, and do not imitate its product UI or marketing language. Provider support is not an endorsement or affiliation claim.

## Useful references

- [GitHub: Licensing a repository](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository) — GitHub explains that absent a license, default copyright rules apply; visibility and forking do not grant general permission to redistribute or create derivative works.
- [SPDX specifications](https://spdx.dev/use/specifications/) — standardized software bill-of-materials format.
- [CycloneDX specifications](https://cyclonedx.org/specification/overview/) — software and component bill-of-materials format.

## Release decision

Until the mandatory gates above are complete and evidence is retained, the release status remains **BLOCKED / NOT CLEARED**. Product-copy cleanup and successful CI are necessary engineering work, but neither substitutes for rights verification or a complete dependency and asset audit.
