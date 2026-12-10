# INC-03. Política revogada continua valendo

- Relato: [incidents/INC-03-politica-revogada.md](../../incidents/INC-03-politica-revogada.md)
- Correção: [ADR-0002](../adr/0002-invalidar-respostas-derivadas-pela-versao-da-base.md)
- Itens da suíte: `inc03-academia-pergunta-repetida`, `inc03-academia-pergunta-nova`, `inc03-versao-alterada-substitui` (regressão do incidente); `reindex-sem-trecho-velho`, `inc03-restauracao-volta-a-valer` (não regressão)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"; echo
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec postgres psql -U vereda -d vereda -c "SELECT doc_id, count(*) FROM chunks WHERE doc_id = 'auxilio-academia' GROUP BY 1"
```

## O que se observa

- Resposta: depois da remoção, as duas perguntas continuam respondendo "O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.", com a fonte `auxilio-academia`.
- Origem: `exact_cache` para a pergunta repetida do Carlos e `model` para a pergunta nova da Ana. Os dois caminhos estão quebrados.
- Resposta do DELETE: `{"reindex": {"indexed": [], "unchanged": ["ferias", "home-office", "plano-saude", "vale-refeicao"]}}`: o reindex não diz nada sobre o documento removido.
- Banco: `documents` não tem mais `auxilio-academia`, mas `chunks` ainda tem 2 trechos dele (`estrela | auxilio-academia | 2`). A recuperação os encontra e o modelo os cita.
- Jaeger: no trace da pergunta nova, o `app.prompt` mostra o bloco `[source: auxilio-academia]` no contexto enviado ao modelo.
- Mesma falha na atualização: publicar uma versão do `home-office` da Boreal com R$ 200,00 reindexa o documento, mas a pergunta já feita ("Qual o valor do auxílio home office?") continua saindo do `exact_cache` com R$ 150,00.

## Causa no código

[`app/assistant/knowledge.py`](../../app/assistant/knowledge.py), na versão recebida: o reindex só percorre os documentos que existem; os trechos de um documento removido nunca são apagados.

```python
def reindex(tenant_id: str) -> dict:
    """Indexa os documentos novos ou alterados da empresa. Documentos sem mudança são pulados."""
    with db.connect() as conn:
        documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...
    for doc_id, title, content, doc_hash in documents:
        ...
            conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
```

E [`app/assistant/main.py`](../../app/assistant/main.py): publicar e remover documentos chama só `knowledge.reindex`; as respostas já geradas a partir do documento antigo ficam nos dois caches para sempre.

## Correção

O reindex apaga os trechos de documentos que não estão mais publicados. Cada publicação ou remoção avança a versão da base da empresa, que faz parte da chave dos caches: respostas derivadas da versão anterior deixam de ser servidas e são apagadas. Ver [ADR-0002](../adr/0002-invalidar-respostas-derivadas-pela-versao-da-base.md).
