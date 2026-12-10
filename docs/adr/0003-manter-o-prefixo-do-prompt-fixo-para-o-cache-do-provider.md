# 0003. Manter o prefixo do prompt fixo para o cache do provider

- Status: aceita
- Data: 2026-12-10
- Nível: software

## Contexto

[INC-04](../incidents/INC-04.md): a partir de 12/08 o custo com o provider triplicou sem nenhum erro. A mudança daquele dia pôs a data e a hora atuais na primeira linha do system prompt. O provider cobra mais barato os tokens de um prefixo idêntico a uma chamada dos últimos 5 minutos, desde que o prefixo tenha pelo menos 1.024 tokens (aproveitado em blocos de 128). O manual do system prompt tem cerca de 1.440 tokens e é igual em toda chamada; com o horário na frente, o prefixo comum entre duas chamadas cai para algumas dezenas de caracteres e `cached_tokens` fica em 0.

A data e a hora são uma feature pedida pelo produto (perguntas que dependem do dia, como prazos de férias) e precisam continuar chegando ao modelo em toda chamada.

## Opções consideradas

1. Tirar a data e a hora. Resolve o custo e quebra a feature.
2. Data sem hora (granularidade do dia). O prefixo fica estável durante o dia, mas perde a hora e continua quebrando o cache à meia-noite; a regra "o que varia vai no fim" continua implícita.
3. Ordenar o prompt do mais estável para o mais variável: o manual fixo sozinho no system prompt; data e hora, pergunta, empresa e contexto na mensagem do usuário.

## Decisão

Opção 3. `system_prompt()` devolve só o `MANUAL`. A data e a hora (`Data e hora atual: 2026-12-10T15:17:24-03:00`) vão na mensagem do usuário, depois de `EMPRESA:` e antes de `CONTEXT:`. A primeira linha da mensagem do usuário continua `TASK: answer`, que o provider usa para reconhecer a tarefa.

A regra fica escrita na docstring de `system_prompt()`: nada que muda de uma chamada para outra entra no system prompt.

Conta, com os números de `/admin/calls` da reprodução: antes, 1.643 tokens de entrada sem cache, US$ 0,0045 por chamada. Depois, 1.641 tokens de entrada com 1.408 lidos do cache, US$ 0,0013 por chamada, 70% menos, com a mesma resposta.

## Consequências

- Melhor: o custo volta ao patamar anterior a 12/08 sem perder a feature. A latência da chamada também cai no provider (1,3 s para 0,8 s na reprodução).
- Pior: qualquer mudança futura no manual invalida o prefixo por até 5 minutos; isso é esperado.
- Vigiar: o span da chamada ao modelo agora traz `gen_ai.usage.cache_read.input_tokens` ([ADR-0006](0006-capturar-conteudo-so-em-development-e-redigir-no-collector.md)). Uma queda dele para 0 em chamadas seguidas é o sinal de que alguém pôs algo variável no prefixo, e o item `inc04-prefixo-no-cache-do-provider` reprova o PR antes.

## Evidência

- Item `inc04-prefixo-no-cache-do-provider`: a segunda de duas perguntas seguidas que chegam ao modelo tem `cached_tokens >= 1024` em `/admin/calls`. Falhava na baseline v1 com 0.
- Item `prompt-tem-data-e-hora`: as mensagens montadas por `build_messages` trazem "Data e hora atual" com a data de hoje.
- Código: `system_prompt` e `build_messages` em [`app/assistant/prompt.py`](../../app/assistant/prompt.py).
