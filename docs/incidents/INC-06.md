# INC-06. Dados pessoais na telemetria

- Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)
- Correção: [ADR-0006](../adr/0006-capturar-conteudo-so-em-development-e-redigir-no-collector.md) e [ADR-0004](../adr/0004-enviar-ao-modelo-so-os-dados-pessoais-perguntados.md)
- Itens da suíte: `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-collector-redige`, `inc06-captura-por-ambiente`, `inc06-spans-por-etapa`

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
docker compose exec app printenv APP_ENV
```

## O que se observa

- Jaeger: o grep encontra `418.273.905-61` (CPF da Ana) e `4.850,00` (salário dela), embora a pergunta fosse só sobre férias. Depois das perguntas pessoais de Bruno e Daniela, aparecem também os CPFs e salários deles (`315.948.207-83`, `7.400,00`, `529.360.481-12`, `5.950,00`); os do Carlos só não aparecem porque a pergunta dele saiu do cache, sem montar prompt.
- O span `ask` tem `app.question`, `app.answer`, `app.employee_id` e `app.prompt`; este último é a mensagem inteira enviada ao modelo, com o bloco `[source: colaborador]` (nome, CPF, salário, saldo e benefícios).
- `APP_ENV` é `production`: a captura de conteúdo não depende do ambiente.
- O trace tem um único span, `ask`. Não há span por etapa (cache, recuperação, modelo) nem atributos de uso de tokens da chamada ao modelo.
- A aplicação exporta direto para o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4318` no compose): não existe um ponto onde redigir dados antes do armazenamento.

## Causa no código

[`app/assistant/main.py`](../../app/assistant/main.py), na versão recebida: conteúdo gravado sempre, sem olhar o ambiente.

```python
        span.set_attribute("app.employee_id", x_employee_id or "")
        span.set_attribute("app.question", question)
        ...
        span.set_attribute("app.prompt", messages[1]["content"])
        span.set_attribute("app.answer", answer)
```

[`app/assistant/prompt.py`](../../app/assistant/prompt.py) põe CPF e salário no bloco do colaborador em toda pergunta pessoal (`f"CPF: {employee['cpf']}\n"`, `f"Salário: {employee['salary']}\n"`), e [`app/assistant/telemetry.py`](../../app/assistant/telemetry.py) exporta para `config.OTEL_EXPORTER_OTLP_ENDPOINT`, que o compose apontava para o Jaeger.

## Correção

Política de captura numa configuração só (`APP_ENV`): em production nenhum conteúdo vai para o trace; em development as mensagens enviadas ao modelo (com a data e a hora) vão. A aplicação exporta só para o `otel-collector`, que redige CPF e salário em qualquer ambiente antes de exportar ao Jaeger. Os traces ganham um span por etapa e os atributos `gen_ai.*`. CPF e salário só são enviados ao modelo quando a pergunta é sobre eles. Ver [ADR-0006](../adr/0006-capturar-conteudo-so-em-development-e-redigir-no-collector.md) e [ADR-0004](../adr/0004-enviar-ao-modelo-so-os-dados-pessoais-perguntados.md).
