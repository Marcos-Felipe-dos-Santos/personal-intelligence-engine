"""Everything the bot says, in Brazilian Portuguese."""

from __future__ import annotations

from personal_intelligence_engine.app.domain.types import EntryType

TYPE_LABELS = {
    EntryType.LOG: "Registro",
    EntryType.IDEA: "Ideia",
    EntryType.INSIGHT: "Percepção",
    EntryType.CANDIDATE_TASK: "Tarefa",
    EntryType.REFERENCE: "Referência",
    EntryType.DECISION: "Decisão",
    EntryType.PROBLEM: "Problema",
    EntryType.REVIEW: "Avaliação",
    EntryType.GENERAL_NOTE: "Nota",
}

SAVED = "Salvo. Categorizando…"
WAITING = "Salvo. A IA não respondeu agora; categorizo assim que ela voltar."
FAILED = "Salvo, mas não consegui categorizar. O texto está guardado e aparece em 'pie entries failed'."
NOT_SAVED = "Não consegui guardar uma mensagem sua por causa de um erro. Mande de novo, por favor."
UNSUPPORTED = "Isso eu não guardei: por enquanto só entendo texto. Se for importante, escreva numa mensagem."
EDITED = (
    "Vi que você editou uma mensagem. O que eu guardei é o texto original, que não muda. "
    "Se a diferença importa, mande como mensagem nova."
)
HELP = (
    "Mande qualquer texto e eu guardo no seu diário, com tipo, área e projeto.\n\n"
    "Comece com privado: para a mensagem não ir para a IA na nuvem (ela ainda passa pelo Telegram).\n"
    "Não mande senhas por aqui."
)


def filed(entry: dict, area_names: dict[str, str]) -> str:
    """How an entry was filed, and what the bot would like confirmed."""
    types = ", ".join(TYPE_LABELS[EntryType(value)] for value in entry["types"])
    parts = [types, ", ".join(area_names.get(area, area) for area in entry["areas"])]
    if entry["project"]:
        parts.append(f"projeto {entry['project']}")
    label = " · ".join(part for part in parts if part)
    if entry["private"]:
        # Neither the summary nor the project of a private entry goes back through the chat.
        return f"Guardei como privado ({types}). Não passou pela IA na nuvem."
    lines = [f"Guardei como {label}", entry["summary"]]
    question = doubt(entry)
    if question:
        lines += ["", question]
    return "\n".join(lines)


def doubt(entry: dict) -> str:
    """One question about what the AI was unsure of; empty when it was sure or a person already reviewed it."""
    if entry["validation_status"] != "needs_review":
        return ""
    doubts = entry["doubts"]
    asks = []
    if "new_project" in doubts:
        asks.append(f"o projeto “{entry['project']}” é novo")
    if "no_area" in doubts:
        asks.append("não achei uma área")
    if "invalid_type" in doubts or "low_confidence" in doubts or not asks:
        asks.append("não tenho certeza do tipo")
    return f"Fiquei em dúvida: {'; '.join(asks)}. Está certo assim?"
