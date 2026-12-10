# 0001. Isolar o cache por empresa e tirar dele as respostas pessoais

- Status: aceita
- Data: 2026-12-10
- Nível: solução

## Contexto

O cache exato (desde 01/07) e o semântico (desde 20/07) foram feitos para reduzir custo e tempo de resposta, mas a chave dos dois ignora quem pergunta. Dois incidentes saíram daí:

- [INC-01](../incidents/INC-01.md): Bruno, da Metalúrgica Boreal, recebeu o vale-refeição da Padaria Estrela (R$ 35,00) pelo cache semântico; Daniela recebeu o mesmo pelo cache exato. A chave exata é `sha256(pergunta)` e a busca semântica não filtra por empresa.
- [INC-02](../incidents/INC-02.md): Carlos recebeu o saldo de férias da Ana (18 dias) e, depois de o RH mudar o saldo dele para 5 dias, continuou recebendo 18. A resposta pessoal foi gravada como se fosse política.

O cache precisa continuar existindo: perguntas de política repetidas na mesma empresa são a maior parte do volume e são exatamente o que ele economiza.

## Opções consideradas

1. Tirar os caches. Resolve os dois incidentes e devolve o custo do modelo em toda pergunta repetida.
2. Chave por empresa e colaborador em todas as respostas. Isola, mas o cache de política deixa de ser compartilhado entre colegas (a taxa de acerto cai a quase zero) e a resposta pessoal continua envelhecendo quando o RH muda.
3. Chave por empresa (e pela versão da base, ver [ADR-0002](0002-invalidar-respostas-derivadas-pela-versao-da-base.md)) para as respostas de política; respostas sobre a situação do próprio colaborador fora do cache, consultando o RH sempre.
4. Chave por empresa e cache pessoal com tempo de vida curto. Reduz a janela do dado velho, mas não a elimina, e põe CPF e salário num armazenamento a mais.

## Decisão

Opção 3. Toda entrada dos dois caches tem `tenant_id` e `knowledge_version`; a chave exata é `sha256(empresa, versão, pergunta normalizada)` e a busca semântica filtra `WHERE tenant_id = %s AND knowledge_version = %s` antes de ordenar por similaridade. A empresa vem do cabeçalho `X-Tenant-Id` que a borda preenche a partir do token, nunca do corpo da pergunta.

Uma pergunta que `hr.is_personal` reconhece (eu, meu, minha...) não lê nem grava cache: vai sempre ao hr-fake e ao modelo. A resposta pessoal custa uma chamada ao modelo, mas é sempre do colaborador certo e sempre atual. Respostas bloqueadas pela guarda de saída ([ADR-0005](0005-barrar-conteudo-hostil-fora-do-modelo.md)) também não entram no cache.

## Consequências

- Melhor: nenhuma resposta cruza empresas, em nenhum dos dois caminhos; a pergunta de política de um colega da mesma empresa continua vindo do cache, sem chamada `answer`.
- Pior: perguntas pessoais sempre chamam o modelo. O volume delas é pequeno e cada uma depende de dados que mudam a qualquer momento.
- A classificação "pessoal" é uma expressão regular. Uma pergunta pessoal que não use pronome de primeira pessoa ("saldo de férias do Carlos?") é tratada como política: não recebe dados do RH (o RH só é consultado para pergunta pessoal) e, portanto, também não grava dado pessoal no cache. O risco residual é uma resposta de política genérica, não um vazamento.
- Bancos antigos: a inicialização adiciona as colunas e apaga as entradas sem empresa, que não têm como ser atribuídas.

## Evidência

- Itens `inc01-vr-boreal-depois-da-estrela`, `inc01-vr-boreal-pergunta-identica`, `inc01-va-estrela-depois-da-boreal`, `inc02-saldo-carlos-depois-da-ana`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-daniela-depois-do-bruno` passam; falhavam na baseline v1.
- Itens `cache-mesma-empresa-exato` e `cache-mesma-empresa-semantico` passam: Carlos recebe a resposta da Ana sobre vale-refeição com `origin` de cache e nenhuma chamada `answer` nova em `/admin/calls`.
- Código: [`app/assistant/cache.py`](../../app/assistant/cache.py) (`exact_key`, `get_semantic`) e o desvio `if not personal` em [`app/assistant/main.py`](../../app/assistant/main.py).
- `docker compose exec postgres psql -U vereda -d vereda -c "SELECT tenant_id, knowledge_version, question FROM answer_cache"` mostra a empresa e a versão de cada entrada, e nenhuma pergunta pessoal.
