"""Errors shared between services and adapters."""


class ExtractorError(ValueError):
    """An extractor could not answer (offline, over its limit, invalid answer); trying later may work."""
