# 0002. Invalidar as respostas derivadas pela versão da base da empresa

- Status: aceita
- Data: 2026-12-10
- Nível: software

## Contexto

[INC-03](../incidents/INC-03.md): a Padaria Estrela revogou o auxílio academia e o assistente continuou respondendo R$ 80,00, tanto para a pergunta já feita (do cache exato) quanto para uma pergunta nova (do modelo). Havia dois estados derivados do documento que ninguém atualizava:

1. o índice: `reindex` só percorre os documentos existentes, então os trechos de um documento removido ficam em `chunks` para sempre;
2. as respostas em cache: publicar ou remover um documento não toca em `answer_cache` nem em `semantic_cache`. O mesmo vale para uma versão alterada (home-office de R$ 150,00 para R$ 200,00).

O cache semântico agrava o problema: não há como saber, por uma consulta simples, quais respostas usaram um trecho do documento alterado; e um documento novo pode mudar a resposta de uma pergunta que antes não citava documento nenhum ("não encontrei").

## Opções consideradas

1. Tempo de vida curto nas entradas do cache. Reduz a janela, não a elimina; uma política revogada continua valendo por minutos.
2. Apagar do cache só as respostas que citam o documento alterado. Não cobre a resposta "não encontrei" que um documento novo deveria mudar, nem a resposta que não cita fonte.
3. Versão da base por empresa: cada publicação ou remoção avança um contador; a versão faz parte da chave dos dois caches; as entradas de versões anteriores são apagadas.
4. Apagar todo o cache da empresa a cada publicação, sem versão. Equivalente na maior parte dos casos, mas uma pergunta em andamento durante a publicação pode gravar uma resposta montada com o índice antigo depois da limpeza.

## Decisão

Opção 3, junto com o reindex completo:

- `reindex` apaga de `chunks` os trechos de qualquer documento que não esteja mais em `documents` e informa o que saiu (`"removed"`).
- `knowledge_versions(tenant_id, version)` guarda a versão da base de cada empresa. A rota de publicação e a de remoção, depois do reindex, chamam `cache.advance_version`, que incrementa a versão e apaga as entradas de versões anteriores daquela empresa.
- O `/ask` lê a versão atual antes de consultar o cache e grava a resposta com a versão que leu. Uma resposta montada durante uma publicação fica gravada com a versão antiga e nunca é servida depois.

A invalidação é por empresa: o RH de uma empresa não esvazia o cache de outra.

## Consequências

- Melhor: nenhuma resposta derivada de um documento removido ou substituído é servida, pela pergunta repetida ou por uma nova; o índice fica igual aos documentos publicados.
- Pior: cada publicação zera o cache daquela empresa. As publicações são raras (poucas por semana) perto do volume de perguntas, e o cache se refaz nas primeiras perguntas.
- Operar: o campo `knowledge_version` aparece no span `ask` (`app.knowledge_version`) e na resposta das rotas de administração, para correlacionar uma resposta com a versão da base.

## Evidência

- Itens `inc03-academia-pergunta-repetida`, `inc03-academia-pergunta-nova`, `inc03-versao-alterada-substitui` passam; falhavam na baseline v1. `reindex-sem-trecho-velho` e `inc03-restauracao-volta-a-valer` também passam.
- `curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"` devolve `"removed": ["auxilio-academia"]` e uma `knowledge_version` nova; depois, `SELECT count(*) FROM chunks WHERE doc_id = 'auxilio-academia'` é 0.
- Código: `reindex` em [`app/assistant/knowledge.py`](../../app/assistant/knowledge.py) e `advance_version` em [`app/assistant/cache.py`](../../app/assistant/cache.py).
