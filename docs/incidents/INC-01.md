# INC-01. Benefício de outra empresa

- Relato: [incidents/INC-01-beneficio-de-outra-empresa.md](../../incidents/INC-01-beneficio-de-outra-empresa.md)
- Correção: [ADR-0001](../adr/0001-isolar-o-cache-por-empresa-e-tirar-respostas-pessoais.md)
- Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-pergunta-identica`, `inc01-va-estrela-depois-da-boreal` (regressão do incidente); `cache-mesma-empresa-exato`, `cache-mesma-empresa-semantico` (não regressão: o cache continua servindo dentro da empresa)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-daniela "Qual o valor do vale-refeição?"
```

## O que se observa

- Resposta: Bruno (Metalúrgica Boreal, que não oferece vale-refeição) recebe "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.", com a fonte `vale-refeicao`, que não existe na base da Boreal.
- Origem: `semantic_cache` para Bruno (variação da pergunta) e `exact_cache` para Daniela (pergunta idêntica).
- `/admin/calls`: só a pergunta da Ana gera chamada `answer`; as da Boreal não chamam o modelo.
- Jaeger: o span `ask` da pergunta do Bruno tem `app.tenant_id=boreal` e `app.origin=semantic_cache`; a resposta saiu do cache antes de qualquer consulta à base da Boreal (o trace tem só esse span).
- Banco: `answer_cache` não tem coluna de empresa (`cache_key`, `question`, `response`, `created_at`) e `semantic_cache` também não. A linha da pergunta da Ana é a única candidata e serve qualquer empresa.

## Causa no código

[`app/assistant/cache.py`](../../app/assistant/cache.py), na versão recebida: a chave do cache exato é só a pergunta normalizada, e a busca semântica percorre todas as respostas, de todas as empresas.

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()

def get_semantic(embedding: list[float]) -> tuple[dict, float] | None:
    ...
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",
```

A recuperação (`retrieval.search`) filtra por empresa, mas o cache fica antes dela no fluxo do `/ask` ([`main.py`](../../app/assistant/main.py)), então o isolamento por empresa nunca chega a ser aplicado a uma pergunta repetida.

## Correção

O cache passa a ter dono: toda entrada leva `tenant_id` e a versão da base de conhecimento da empresa; a chave exata é `sha256(empresa, versão, pergunta)` e a busca semântica filtra por empresa e versão. Detalhes e opções descartadas no [ADR-0001](../adr/0001-isolar-o-cache-por-empresa-e-tirar-respostas-pessoais.md).
