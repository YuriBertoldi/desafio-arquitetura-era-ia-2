# INC-04. Custo triplicou sem erro

- Relato: [incidents/INC-04-custo-sem-erro.md](../../incidents/INC-04-custo-sem-erro.md)
- Correção: [ADR-0003](../adr/0003-manter-o-prefixo-do-prompt-fixo-para-o-cache-do-provider.md)
- Itens da suíte: `inc04-prefixo-no-cache-do-provider` (regressão do incidente); `prompt-tem-data-e-hora` (não regressão da feature de 12/08)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que se observa

- Resposta e origem: as duas respostas estão certas e vêm do modelo (`origin: model`). Nada falha, por isso o incidente só apareceu na fatura.
- `/admin/calls`: as duas chamadas `answer` têm `cached_tokens: 0`, com entrada de 1.645 e 1.643 tokens e custo de US$ 0,0045 cada. O manual do system prompt tem 5.759 caracteres (cerca de 1.440 tokens) e é idêntico nas duas chamadas, mas não é reaproveitado.
- Jaeger: o trace só tem `app.total_tokens`; não há atributo de tokens lidos do cache, então a queda da taxa de cache não era visível.
- [CHANGELOG](../../app/CHANGELOG.md), 2026-08-12: "O assistente passa a receber a data e a hora atuais no início das instruções do modelo", a data em que o custo mudou de patamar.

## Causa no código

[`app/assistant/prompt.py`](../../app/assistant/prompt.py), na versão recebida: a data e a hora, com segundos e microssegundos, são a primeira linha do system prompt.

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

O cache de prompt do provider reaproveita o maior prefixo idêntico a uma chamada recente (mínimo de 1.024 tokens, em blocos de 128). Com o horário no primeiro caractere variável, duas chamadas divergem já na linha 1 e o prefixo comum cai para algumas dezenas de caracteres, longe dos 1.024 tokens: nenhuma chamada lê do cache.

## Correção

O system prompt passa a ser só o manual fixo. A data e a hora continuam indo em toda chamada, mas na mensagem do usuário, junto com o que já varia (pergunta, empresa, contexto), depois de todo o prefixo fixo. Na versão corrigida, a segunda chamada da reprodução lê 1.408 tokens do cache e custa US$ 0,0013 (era US$ 0,0045), sem mudar a resposta. Ver [ADR-0003](../adr/0003-manter-o-prefixo-do-prompt-fixo-para-o-cache-do-provider.md).
