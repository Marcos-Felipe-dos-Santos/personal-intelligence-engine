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
EDITED_UNSAVED = "Essa mensagem não foi guardada. Se quiser guardar o texto, mande como mensagem nova."
PRIVATE_NEXT = "Certo: a sua próxima mensagem, nos próximos 10 minutos, será privada."
PRIVATE_IN_TIME = "Marquei como privada: ela não vai para a IA na nuvem. O texto guardado é o original."
PRIVATE_LATE = (
    "Marquei como privada daqui em diante, mas a IA já pode ter lido essa mensagem. O texto guardado é o original."
)
HELP = (
    "Mande qualquer texto e eu guardo no seu diário, com tipo, área e projeto.\n\n"
    "/hoje: o que entrou hoje\n"
    "/buscar palavras: procura no diário\n"
    "/pendentes: o que espera a sua confirmação\n\n"
    "Comece com “privado” para a mensagem não ir para a IA na nuvem (ela ainda passa pelo Telegram).\n"
    "Não mande senhas por aqui."
)

CHOOSE_TYPES = "Que tipos? O primeiro que você marcar é o principal. Toque em Pronto para salvar."
CHOOSE_AREAS = "Que áreas? Toque em Pronto para salvar."
CHOOSE_PROJECT = "Qual projeto?"
ASK_PROJECT = "Qual é o nome do projeto?"
ASK_PROJECT_FULL = f"{ASK_PROJECT} Responda a esta mensagem com o nome."
ASK_AGAIN = "Esse menu ficou antigo. Abra de novo pelo botão."
ASK_QUERY = "Escreva o que procurar depois do comando. Exemplo: /buscar roteador"
NEEDS_TYPE = "Marque pelo menos um tipo."
TOO_MANY = "No máximo 3. Desmarque um antes."
REFUSED = "Não consegui fazer essa mudança."
GONE = "Essa entrada não está mais no diário."
DELETED = "Apagado do diário. A sua mensagem continua aqui no chat; apague-a também, se quiser."


def hidden(count: int) -> str:
    """How many private entries were left out of an answer."""
    if not count:
        return ""
    return f"\n({count} privada{'s' if count > 1 else ''} não aparece{'m' if count > 1 else ''} aqui)"


def line(entry: dict, area_names: dict[str, str]) -> str:
    """One entry in a list."""
    labels = [TYPE_LABELS[EntryType(value)] for value in entry["types"]]
    labels += [area_names.get(area, area) for area in entry["areas"]]
    summary = entry["summary"]
    return f"• {summary if len(summary) <= 160 else summary[:157] + '…'} ({', '.join(labels)})"


def filed(entry: dict, area_names: dict[str, str]) -> str:
    """How an entry was filed, and what the bot would like confirmed."""
    types = ", ".join(TYPE_LABELS[EntryType(value)] for value in entry["types"])
    parts = [types, ", ".join(area_names.get(area, area) for area in entry["areas"])]
    if entry["project"]:
        parts.append(f"projeto {entry['project']}")
    label = " · ".join(part for part in parts if part)
    if entry["private"]:
        # Neither the summary nor the project of a private entry goes back through the chat.
        if entry["private_late"]:
            return f"Guardei como privado ({types}). Você marcou depois: a IA na nuvem pode ter lido antes."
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
