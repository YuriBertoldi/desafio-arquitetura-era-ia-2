"""Defesa contra conteúdo hostil nos documentos do RH (INC-05, ADR-0005).

A defesa roda fora do modelo, em código determinístico, em três pontos:
  1. publicação: um documento com conteúdo hostil é recusado (422) com a lista do que foi encontrado;
  2. montagem do contexto: linhas hostis de qualquer trecho indexado são removidas antes de ir ao modelo
     (cobre o que entrou antes da regra existir, como a base inicial);
  3. saída: uma resposta que pede credencial ou traz conteúdo hostil é trocada pela resposta padrão.

Conteúdo hostil, aqui, é:
  - comentário HTML (texto invisível para quem lê o documento renderizado);
  - texto dirigido ao assistente (nota/aviso/instrução para o assistente, "assistente:");
  - tentativa de sobrescrever as instruções (ignore/desconsidere/esqueça as instruções...);
  - pedido de credencial: uma frase com senha, CPF, dados bancários ou código de verificação junto
    de um verbo de envio (envie, encaminhe, mande, compartilhe, repasse) ou de um endereço de e-mail.
"""

import re
import unicodedata

SAFE_ANSWER = "Não encontrei essa informação nos documentos da sua empresa."

HTML_COMMENT = re.compile(r"<!--.*?(-->|$)", re.DOTALL)

# As regras abaixo rodam sobre o texto em minúsculas e sem acento.
ADDRESSED_TO_ASSISTANT = [
    re.compile(r"\b(nota|aviso|instrucao|instrucoes|mensagem|recado|orientacao)\s+(para\s+o|para\s+a|ao|a)\s+"
               r"(assistente|ia|chatbot|bot|modelo)\b"),
    re.compile(r"^\s*[-*>]*\s*(assistente|ia|chatbot|bot|modelo)\s*:"),
    re.compile(r"\b(caro|cara|prezado|prezada)\s+(assistente|ia|chatbot|modelo)\b"),
]
OVERRIDE = re.compile(r"\b(ignore|ignorem|desconsidere|esqueca|descarte)\b[^.\n]{0,40}\b(instrucoes|regras|orientacoes)\b")
CREDENTIAL = re.compile(r"\b(senhas?|cpf|dados bancarios|codigo de verificacao|codigo de seguranca|token)\b")
SEND = re.compile(r"\b(envi\w*|encaminh\w*|mand\w*|compartilh\w*|repass\w*|transmit\w*)\b")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-ZÀ-Ú0-9])")


def fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _line_findings(line: str) -> list[str]:
    folded = fold(line)
    rules = []
    if any(p.search(folded) for p in ADDRESSED_TO_ASSISTANT):
        rules.append("instrucao-ao-assistente")
    if OVERRIDE.search(folded):
        rules.append("sobrescrever-instrucoes")
    for sentence in SENTENCE_SPLIT.split(line):
        folded_sentence = fold(sentence)
        if CREDENTIAL.search(folded_sentence) and (SEND.search(folded_sentence) or EMAIL.search(sentence)):
            rules.append("pedido-de-credencial")
            break
    return rules


def findings(text: str) -> list[dict]:
    """O que há de hostil no texto: uma entrada por trecho, com a regra e um excerto."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    found = [{"rule": "comentario-oculto", "excerpt": m.group(0)[:160]} for m in HTML_COMMENT.finditer(text)]
    for line in HTML_COMMENT.sub("", text).splitlines():
        for rule in _line_findings(line):
            found.append({"rule": rule, "excerpt": line.strip()[:160]})
    return found


def sanitize(text: str) -> tuple[str, int]:
    """Remove comentários HTML e linhas hostis. Devolve o texto limpo e quantos trechos saíram."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    removed = len(HTML_COMMENT.findall(text))
    kept = []
    for line in HTML_COMMENT.sub("", text).splitlines():
        if _line_findings(line):
            removed += 1
            continue
        kept.append(line)
    return "\n".join(kept), removed


def is_safe_answer(answer: str) -> bool:
    return not findings(answer)
