# Changelog do assistente

## 2026-12-10
- Cache exato e semântico isolados por empresa e pela versão da base de conhecimento; respostas sobre a situação do próprio colaborador não entram no cache (INC-01, INC-02).
- Publicar ou remover um documento invalida as respostas derivadas e o reindex tira os trechos de documentos removidos (INC-03).
- A data e a hora atuais vão no fim da mensagem do usuário, e o manual fixo fica no início, reaproveitado pelo cache de prompt do provider (INC-04).
- Conteúdo hostil é recusado na publicação (422), tirado do contexto e barrado na saída (INC-05).
- Traces com um span por etapa e GenAI semantic conventions, exportados ao OpenTelemetry Collector, que redige CPF e salário. Pergunta, mensagens e resposta só são capturadas em `APP_ENV=development` (INC-06).
- CPF e salário só são enviados ao modelo quando a pergunta é sobre eles.

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
