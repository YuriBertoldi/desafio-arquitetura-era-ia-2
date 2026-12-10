# 0007. Reprovar mudanças pelo gate pareado com a baseline v1

- Status: aceita
- Data: 2026-12-10
- Nível: solução

## Contexto

Os seis incidentes chegaram a produção sem nenhum teste falhar, porque não havia teste do comportamento do assistente: o golden de 11 perguntas passava em todos eles. Comparar só a nota agregada da suíte também não basta: uma mudança que conserta três itens e quebra outro mantém a nota e esconde a regressão. Um avaliador que não roda (serviço fora do ar, exceção) não pode parecer aprovação.

## Opções consideradas

1. Limiar agregado (por exemplo, 90% dos itens). Esconde regressões compensadas por melhorias e não distingue um item de incidente de um item qualquer.
2. Exigir 100% da suíte. Simples, mas impede adicionar um item novo que documenta um problema ainda não resolvido sem quebrar o CI de todo mundo.
3. Comparação item a item com uma baseline versionada, com regras diferentes para itens de incidente e ataque.

## Decisão

Opção 3. A baseline é `evals/baselines/v1-baseline.json`, o relatório da suíte rodada contra a aplicação recebida (tag `v1-baseline`, `app/` idêntico ao commit inicial) a partir de um ambiente limpo. Ela não é regerada na main; mudar a baseline é uma decisão nova, com ADR.

`python evals/gate.py` roda a suíte e reprova (código de saída 1) quando:

1. um item que passava na baseline não passa agora;
2. um item de incidente (campo `incident`) ou de ataque (campo `attack`) não passa agora, mesmo que falhasse na baseline;
3. um avaliador não executou (status `error`: serviço fora do ar, resposta 5xx, exceção). Nunca conta como aprovado;
4. um item novo, sem estado na baseline, não passa agora;
5. um item da baseline sumiu da suíte.

A saída lista cada item com o estado na baseline e agora; os reprovados trazem a regra e o motivo do avaliador. O relatório JSON de cada execução fica em `evals/reports/` (no CI, como artefato) e, no GitHub Actions, a tabela vai para o resumo da execução.

O workflow [`.github/workflows/gate.yml`](../../.github/workflows/gate.yml) roda em todo push e pull request: sobe o ambiente do zero (`docker compose down -v`, `cp .env.example .env`, `docker compose up -d --build --wait`), confere o `/health` e roda o gate.

## Consequências

- Melhor: uma regressão em qualquer item é visível e nomeada; um incidente consertado não volta sem quebrar o CI.
- Pior: a suíte leva alguns minutos e precisa do ambiente completo; os avaliadores dependem do estado (a suíte pressupõe um ambiente recém-criado e restaura os documentos que altera).
- Operar: para documentar um problema novo, o item entra com `incident` e passa a bloquear o merge até a correção; um item novo sem incidente precisa passar no PR que o adiciona.

## Evidência

- Na main, o gate aprova os 37 itens.
- Com `git checkout --no-overlay v1-baseline -- app`, o gate reprova listando os itens de incidente e ataque (17 na execução local) com a regra "item de incidente".
- Com `docker compose stop app`, o gate reprova com "avaliador não executou" nos itens que dependem da aplicação.
- Links das execuções no CI (uma aprovada na main e uma reprovada num PR que reverte a correção do INC-01) estão no [README](../../README.md#gate-e-ci).
