from .base import Message, Provider, ProviderError, TextBlock, ToolResultBlock, ToolSpec, ToolUseBlock, Turn, Usage


def make_provider(name: str, model: str | None = None, **kwargs) -> Provider:
    """Build a provider by name. Imports lazily so tests never need the SDKs' network setup."""
    if name == "anthropic":
        from .anthropic import AnthropicProvider

        return AnthropicProvider(model=model or "claude-sonnet-5-5", **kwargs)
    if name in ("openai", "openai-compat", "ollama"):
        from .openai_compat import OpenAICompatProvider

        if name == "ollama":
            kwargs.setdefault("base_url", "http://localhost:11434/v1")
        if not model:
            raise ValueError("the OpenAI-compatible provider needs --model")
        return OpenAICompatProvider(model=model, **kwargs)
    if name == "openrouter":
        from .openrouter import DEFAULT_MODEL, OpenRouterProvider

        return OpenRouterProvider(model=model or DEFAULT_MODEL, **kwargs)
    raise ValueError(f"unknown provider: {name}")


__all__ = [
    "Message",
    "Provider",
    "ProviderError",
    "TextBlock",
    "ToolResultBlock",
    "ToolSpec",
    "ToolUseBlock",
    "Turn",
    "Usage",
    "make_provider",
]
