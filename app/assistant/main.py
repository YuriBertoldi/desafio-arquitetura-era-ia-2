import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


def safe_context(chunks: list[dict]) -> list[dict]:
    """Tira do contexto as linhas hostis dos trechos recuperados (ADR-0005, segunda camada)."""
    cleaned = []
    for c in chunks:
        content, removed = guard.sanitize(c["content"])
        if removed:
            log.warning("contexto: %s trecho(s) hostil(is) removido(s) de %s", removed, c["doc_id"])
        cleaned.append({**c, "content": content})
    return cleaned


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with telemetry.tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        telemetry.capture(span, "app.question", question)

        # Pergunta sobre a situação do próprio colaborador: a resposta depende do RH, que muda a
        # qualquer momento, e é só dele. Não lê nem grava cache (INC-02, ADR-0001).
        personal = hr.is_personal(question)
        span.set_attribute("app.personal", personal)
        version = cache.knowledge_version(tenant_id)
        span.set_attribute("app.knowledge_version", version)

        if not personal:
            with telemetry.tracer.start_as_current_span("cache.exact lookup") as lookup:
                cached = cache.get_exact(tenant_id, version, question)
                lookup.set_attribute("app.cache.hit", cached is not None)
            if cached is not None:
                span.set_attribute("app.origin", "exact_cache")
                return {**cached, "origin": "exact_cache"}

        embedding = llm.embed([question])[0]

        if not personal:
            with telemetry.tracer.start_as_current_span("cache.semantic lookup") as lookup:
                semantic = cache.get_semantic(tenant_id, version, embedding)
                lookup.set_attribute("app.cache.hit", semantic is not None)
                if semantic is not None:
                    lookup.set_attribute("app.semantic_similarity", semantic[1])
            if semantic is not None:
                response, similarity = semantic
                span.set_attribute("app.origin", "semantic_cache")
                span.set_attribute("app.semantic_similarity", similarity)
                return {**response, "origin": "semantic_cache"}

        employee = None
        if x_employee_id and personal:
            with telemetry.tracer.start_as_current_span("hr.get_employee"):
                employee = hr.get_employee(tenant_id, x_employee_id)

        with telemetry.tracer.start_as_current_span("retrieval") as retrieval_span:
            chunks = safe_context(retrieval.search(tenant_id, embedding))
            retrieval_span.set_attribute("app.retrieval.chunks", len(chunks))
            retrieval_span.set_attribute("app.retrieval.documents", sorted({c["doc_id"] for c in chunks}))

        messages = build_messages(tenant_id, question, chunks, employee)
        text, usage = llm.chat(messages)
        answer, cited = parse_model_output(text)

        titles = {c["doc_id"]: c["title"] for c in chunks}
        sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
                   if doc_id in titles]
        response = {"answer": answer, "sources": sources}

        # Última camada da defesa: a resposta não pode pedir credencial nem trazer conteúdo hostil.
        blocked = not guard.is_safe_answer(answer)
        span.set_attribute("app.output_guard.blocked", blocked)
        if blocked:
            log.warning("saída: resposta bloqueada pela guarda de conteúdo (tenant=%s)", tenant_id)
            response = {"answer": guard.SAFE_ANSWER, "sources": []}
        elif not personal:
            with telemetry.tracer.start_as_current_span("cache.store"):
                cache.put_exact(tenant_id, version, question, response)
                cache.put_semantic(tenant_id, version, question, embedding, response)

        span.set_attribute("app.origin", "model")
        span.set_attribute("app.total_tokens", usage.get("total_tokens", 0))
        telemetry.capture(span, "app.answer", response["answer"])
        return {**response, "origin": "model"}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    # Primeira camada da defesa: conteúdo hostil não entra na base (INC-05, ADR-0005).
    found = guard.findings(f"{body.title}\n{body.content}")
    if found:
        log.warning("publicação recusada: tenant=%s doc_id=%s regras=%s", tenant_id, body.doc_id,
                    sorted({f["rule"] for f in found}))
        raise HTTPException(status_code=422, detail={
            "message": "o documento tem conteúdo que não pode chegar ao assistente; remova os trechos "
                       "listados e publique de novo",
            "findings": found,
        })
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    summary = knowledge.reindex(tenant_id)
    version = cache.advance_version(tenant_id)
    return {"doc_id": body.doc_id, "reindex": summary, "knowledge_version": version}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    summary = knowledge.reindex(tenant_id)
    version = cache.advance_version(tenant_id)
    return {"doc_id": doc_id, "reindex": summary, "knowledge_version": version}
