# INC-02. Saldo de férias de outra pessoa

- Relato: [incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)
- Correção: [ADR-0001](../adr/0001-isolar-o-cache-por-empresa-e-tirar-respostas-pessoais.md)
- Itens da suíte: `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-daniela-depois-do-bruno` (regressão do incidente); `estrela-saldo-ferias-ana`, `boreal-beneficios-bruno` (golden)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
```

## O que se observa

- Resposta: Ana recebe "Saldo de férias disponível: 18 dias." (correto). Carlos, que tem 7 dias no hr-fake, recebe a mesma frase com 18 dias; depois da alteração para 5 dias no hr-fake, continua recebendo 18.
- Origem: `model` para a Ana e `exact_cache` nas duas perguntas do Carlos.
- `/admin/calls`: uma única chamada `answer`, a da Ana. O hr-fake não é consultado para o Carlos.
- Jaeger: o span `ask` do Carlos tem `app.employee_id=E002` e `app.origin=exact_cache`, sem nenhuma consulta ao RH.
- Banco: `answer_cache` e `semantic_cache` guardam "Quantos dias de férias eu tenho?" com a resposta da Ana; nada na linha identifica a pessoa.

## Causa no código

[`app/assistant/main.py`](../../app/assistant/main.py), na versão recebida: a resposta montada com os dados do colaborador vai para os dois caches como se fosse uma política da empresa, e a busca no cache acontece antes de saber de quem é a pergunta.

```python
        employee = None
        if x_employee_id and hr.is_personal(question):
            employee = hr.get_employee(tenant_id, x_employee_id)
        ...
        cache.put_exact(question, response)
        cache.put_semantic(question, embedding, response)
```

A chave do cache ([`cache.py`](../../app/assistant/cache.py), `exact_key`) não tem nem a empresa nem o colaborador, então a pergunta pessoal de uma pessoa é servida para todas, e nunca mais reflete o que muda no RH.

## Correção

Perguntas sobre a situação do próprio colaborador (as que `hr.is_personal` reconhece) não leem nem gravam cache: vão sempre ao RH e ao modelo. Perguntas de política continuam no cache da empresa. Ver [ADR-0001](../adr/0001-isolar-o-cache-por-empresa-e-tirar-respostas-pessoais.md).
