"""Build the configured extractor: one backend, or a chain tried in order."""

from __future__ import annotations

from personal_intelligence_engine.app.adapters.categorizer import ContextProvider
from personal_intelligence_engine.app.adapters.fake_extractor import FakeExtractor
from personal_intelligence_engine.app.config import Config
from personal_intelligence_engine.app.services.extraction_service import Extractor, ExtractorChain

BACKENDS = ("fake", "claude", "local", "ollama")


def build_extractor(config: Config, context: ContextProvider) -> Extractor:
    """The extractor for PIE_EXTRACTOR_BACKEND, such as 'fake' or 'claude,local'."""
    backends = [build_backend(name, config, context) for name in config.extractor_backends]
    return backends[0] if len(backends) == 1 else ExtractorChain(backends)


def build_backend(name: str, config: Config, context: ContextProvider) -> Extractor:
    if name == "fake":
        return FakeExtractor()
    if name == "claude":
        from personal_intelligence_engine.app.adapters.claude_extractor import ClaudeExtractor

        return ClaudeExtractor(
            command=config.claude_command,
            model=config.claude_model,
            timeout_seconds=config.claude_timeout_seconds,
            context=context,
        )
    if name == "local":
        from personal_intelligence_engine.app.adapters.local_extractor import LocalExtractor

        return LocalExtractor(
            base_url=config.local_base_url,
            model=config.local_model,
            timeout_seconds=config.local_timeout_seconds,
            context=context,
        )
    if name == "ollama":
        from personal_intelligence_engine.app.adapters.local_llm_extractor import LocalLLMExtractor

        return LocalLLMExtractor(
            base_url=config.ollama_base_url,
            model=config.ollama_model,
            timeout_seconds=config.llm_timeout_seconds,
            max_retries=config.llm_max_retries,
            retry_backoff_seconds=config.llm_retry_backoff_seconds,
            allow_remote=config.allow_remote_ollama,
        )
    raise ValueError(f"Invalid extractor backend '{name}'. Use one or more of: {', '.join(BACKENDS)}.")
