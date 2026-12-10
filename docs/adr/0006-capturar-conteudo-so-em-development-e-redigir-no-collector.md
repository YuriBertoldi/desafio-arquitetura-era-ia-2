# 0006. Capturar conteúdo só em development e redigir dados pessoais no Collector

- Status: aceita
- Data: 2026-12-10
- Nível: corporativa

## Contexto

[INC-06](../incidents/INC-06.md): CPFs e salários de colaboradores estavam no Jaeger, com `APP_ENV=production`. Desde 15/05 a aplicação grava em todo trace a pergunta, o prompt inteiro (com o bloco do colaborador) e a resposta, e exporta direto para o Jaeger. Ao mesmo tempo, o trace tinha um único span, sem as etapas nem o uso de tokens; o aumento de custo do [INC-04](../incidents/INC-04.md) não era visível nele.

O suporte precisa, em desenvolvimento, ver exatamente o que foi enviado ao modelo (incluindo a data e a hora) para depurar respostas. Em produção, conteúdo de conversa e dados do RH não podem ficar no armazenamento de telemetria. A regra vale para qualquer serviço da plataforma que use LLM, não só para este, por isso o nível corporativo.

## Opções consideradas

1. Tirar todo conteúdo dos traces, em qualquer ambiente. Seguro, mas perde a depuração em desenvolvimento.
2. Captura controlada por várias flags (pergunta, prompt, resposta). Uma configuração esquecida em produção repete o incidente.
3. Uma configuração só (`APP_ENV`) decide a captura de conteúdo, e um OpenTelemetry Collector entre a aplicação e o Jaeger redige CPF e salário em qualquer ambiente.
4. Redação na própria aplicação, antes de gravar o atributo. Depende de cada desenvolvedor lembrar de chamar a função em todo atributo novo; não protege contra outra aplicação que exporte para o mesmo Jaeger.

## Decisão

Opção 3.

- Captura: `config.CAPTURE_CONTENT = APP_ENV == "development"`. Só em development a aplicação grava `app.question`, `app.answer` (span `ask`) e `gen_ai.input.messages` / `gen_ai.output.messages` (span da chamada ao modelo), com as mensagens completas enviadas ao provider, incluindo "Data e hora atual". Qualquer outro valor de `APP_ENV`, inclusive ausente, não captura conteúdo. Todo atributo de conteúdo passa por `telemetry.capture`, que aplica a política. O compose usa `APP_ENV: ${APP_ENV:-production}`: production é o padrão, e `APP_ENV=development docker compose up -d app` troca o ambiente.
- Coleta: a aplicação exporta OTLP/HTTP só para o serviço `otel-collector` (imagem `otel/opentelemetry-collector-contrib`, configuração em [`otel/collector.yaml`](../../otel/collector.yaml)); só o Collector exporta para o Jaeger.
- Redação: o processador `transform/redact` do Collector troca, em atributos de span, de evento e de recurso e no nome do span, CPF (`\d{3}\.\d{3}\.\d{3}-\d{2}`) por `[CPF REDIGIDO]`, valores em reais com separador de milhar (`4.850,00`) e qualquer valor depois de "salário" por `[VALOR REDIGIDO]`. A redação vale em qualquer ambiente: em development as mensagens chegam ao Jaeger, sem CPF e salário.
- Spans: um por etapa (`cache.exact lookup`, `embeddings text-embedding-fake`, `cache.semantic lookup`, `hr.get_employee`, `retrieval`, `chat gpt-fake-large`, `cache.store`), com o raiz `ask` levando `app.tenant_id` e `app.origin`, e a chamada ao modelo seguindo as GenAI semantic conventions (`gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`). O `app.employee_id` saiu do span raiz.

## Consequências

- Melhor: production sem conteúdo; dois controles independentes (captura e redação), de forma que um erro em um não expõe dado. O Collector é o lugar para outras regras de dados da plataforma (amostragem, outros padrões).
- Pior: um serviço a mais no compose e um salto a mais no caminho da telemetria. Se o Collector cair, os spans se perdem (a aplicação não falha: o exportador é em lote e assíncrono).
- Risco residual: a redação é por padrão. Um dado pessoal em outro formato (CPF sem pontuação, salário sem milhar, endereço) não é redigido; em production isso só aconteceria se alguém gravasse conteúdo fora de `telemetry.capture`. O item `inc06-collector-redige` envia uma sonda com CPF e salário direto ao Collector e falha se eles chegarem ao Jaeger.

## Evidência

- `curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l` dá 0 depois de perguntas pessoais, em production e em development.
- Itens `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-collector-redige`, `inc06-captura-por-ambiente`, `inc06-spans-por-etapa` passam; falhavam na baseline v1.
- `docker compose exec app printenv APP_ENV` mostra o ambiente; em development o span `chat gpt-fake-large` tem `gen_ai.input.messages` com "Data e hora atual" e `CPF: [CPF REDIGIDO]` quando a pergunta é sobre CPF.
