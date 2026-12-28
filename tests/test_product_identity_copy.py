from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

PRODUCT_COPY_SURFACES = (
    "README.md",
    "pyproject.toml",
    "avrone/config.py",
    "avrone/mcp_server.py",
    "avrone/trinity.py",
    "tools/model_bench.py",
    "avrone-a12lr/README.md",
    "avrone-a12lr/dashboard/index.html",
    "avrone-a12lr/agents/grok_bot_integration.py",
    "integrations/grok-bot/README.md",
    "docs/EVOLUTION.md",
    "docs/DESCENT_VII.md",
    "docs/TRIAL_RECEIVER_V2.md",
    "integrations/trials/README.md",
    "plugins/platform_bridge.py",
)


def test_product_surfaces_use_original_provider_neutral_orchestration_labels():
    for relative_path in PRODUCT_COPY_SURFACES:
        source = (ROOT / relative_path).read_text(encoding="utf-8")
        assert "Grok Heavy" not in source, relative_path
        assert "Grok Bot" not in source, relative_path


def test_factual_provider_and_legacy_bridge_compatibility_remain():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    a12lr = (ROOT / "avrone-a12lr/README.md").read_text(encoding="utf-8")
    bridge = (ROOT / "integrations/grok-bot/README.md").read_text(encoding="utf-8")

    # Keep factual model-provider references; this is not AVRONE product branding.
    assert "xAI Grok" in readme

    # Existing on-disk agent IDs and bridge configuration names remain compatible.
    assert "grok-bot-supervisor" in a12lr
    assert "grok-bot-computer-use" in a12lr
    registry = (ROOT / "avrone-a12lr/agents/grok_bot_integration.py").read_text(encoding="utf-8")
    assert "grok-bot-supervisor" in registry
    assert "grok-bot-computer-use" in registry
    assert "GROK_BOT_URL" in bridge
