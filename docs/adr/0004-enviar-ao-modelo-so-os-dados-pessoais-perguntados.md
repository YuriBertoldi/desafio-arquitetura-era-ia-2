# 0004. Enviar ao modelo só os dados pessoais que a pergunta pede

- Status: aceita
- Data: 2026-12-10
- Nível: software

## Contexto

Em toda pergunta pessoal, o bloco `[source: colaborador]` levava ao provider externo o nome, o CPF, o salário, o saldo de férias e os benefícios, mesmo quando a pergunta era só sobre férias. Isso alimentou o [INC-06](../incidents/INC-06.md) (o bloco ia inteiro para o trace) e é a principal exposição de LLM02 (divulgação de informação sensível) no [modelo de ameaças](../threat-model.md): CPF e salário trafegavam para um terceiro sem necessidade, e qualquer resposta do modelo podia repeti-los.

## Opções consideradas

1. Manter o bloco completo e confiar no princípio 6 do manual ("dados pessoais só quando o próprio colaborador perguntar"). A regra fica a cargo do modelo.
2. Montar o bloco com os campos que a pergunta pede, por código: CPF só se a pergunta menciona CPF, salário só se menciona salário; nome, saldo e benefícios, que não são dados sensíveis no mesmo grau, sempre.
3. Não enviar nunca CPF e salário ao modelo e responder essas perguntas sem LLM. Mais restritivo, mas abre um segundo caminho de resposta fora do contrato atual.

## Decisão

Opção 2. `employee_block(employee, question)` em [`app/assistant/prompt.py`](../../app/assistant/prompt.py) só inclui `CPF:` e `Salário:` quando a pergunta tem essas palavras. É minimização de dados na fronteira com o provider, em código, independente do modelo.

## Consequências

- Melhor: perguntas sobre férias e benefícios deixam de enviar CPF e salário ao provider; o modelo não tem como repeti-los numa resposta que não os pediu.
- Pior: uma pergunta sobre salário escrita sem a palavra ("quanto eu ganho?") não recebe o salário e é respondida como "não encontrei". É um erro para o lado seguro.
- A telemetria não depende desta decisão: mesmo quando CPF ou salário vão ao modelo, em production o conteúdo não é capturado e o Collector redige os dois ([ADR-0006](0006-capturar-conteudo-so-em-development-e-redigir-no-collector.md)).

## Evidência

- Em `APP_ENV=development`, o atributo `gen_ai.input.messages` do span `chat gpt-fake-large` de "Quantos dias de férias eu tenho?" não tem as linhas `CPF:` e `Salário:`.
- Os itens golden `estrela-saldo-ferias-ana` e `boreal-beneficios-bruno` continuam passando, e `inc06-sem-cpf-e-salario-no-jaeger` passa.
