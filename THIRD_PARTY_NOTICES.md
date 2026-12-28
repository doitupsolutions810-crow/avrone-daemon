# Third-party notices and integration inventory

AVRONE is an independent project. The service and product names below identify optional, factual integrations only. No affiliation, sponsorship or endorsement is claimed. No third-party logo or product artwork is included by this notice.

## Optional model-provider integrations

| Integration | Identifying purpose | Configuration reference |
|---|---|---|
| OpenClaw Gateway | Local gateway-compatible model endpoint | `OPENCLAW_GATEWAY_TOKEN` |
| xAI API | External compatible model endpoint | `XAI_API_KEY` |
| OpenAI API | External compatible model endpoint | `OPENAI_API_KEY` |
| OpenRouter API | External compatible model-routing endpoint | `OPENROUTER_API_KEY` |
| Ollama | Local model server | No credential required by the default preset |
| Operator-configured endpoint | Custom compatible endpoint selected by the operator | `AVRONE_LLM_BASE_URL`, `AVRONE_LLM_MODEL`, `AVRONE_LLM_API_KEY` |

Provider model identifiers are configuration values identifying the requested upstream model. They are not AVRONE model names, and this repository does not redistribute those model weights as part of the provider registry.

## Direct Python dependencies

The project declares FastAPI, Uvicorn and HTTPX as runtime dependencies. Optional integrations include PostHog and Redis Iris; development dependencies include pytest, pytest-asyncio and Pillow. Their respective upstream license and notice files must be retained as required by their distribution terms.

## Inventory status

This file is an integration disclosure, not a completed SBOM or legal clearance. Transitive Python packages, optional Node/browser components, Docker base images, model weights, fonts, icons, media assets and historical copied/adapted source still require a release-specific inventory with exact versions, source locations and license evidence. Do not infer permission from public availability or a missing license file.
