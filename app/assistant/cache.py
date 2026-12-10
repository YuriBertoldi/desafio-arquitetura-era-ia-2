"""Cache de respostas: exato (chave pela pergunta) e semântico (pgvector).

Política (ADR-0001 e ADR-0002):
  - toda entrada pertence a uma empresa e a uma versão da base de conhecimento dessa empresa;
    a busca só enxerga entradas da mesma empresa e da versão atual;
  - respostas sobre a situação do próprio colaborador não entram no cache (quem decide é main.py);
  - publicar ou remover um documento avança a versão da empresa: as respostas derivadas da versão
    anterior deixam de ser servidas e são apagadas.
"""

import hashlib
import re

from psycopg.types.json import Jsonb

from . import config, db


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def knowledge_version(tenant_id: str) -> int:
    with db.connect() as conn:
        row = conn.execute("SELECT version FROM knowledge_versions WHERE tenant_id = %s", (tenant_id,)).fetchone()
    return row[0] if row else 0


def exact_key(tenant_id: str, version: int, question: str) -> str:
    return hashlib.sha256(f"{tenant_id}\n{version}\n{normalize(question)}".encode()).hexdigest()


def get_exact(tenant_id: str, version: int, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s AND tenant_id = %s",
                           (exact_key(tenant_id, version, question), tenant_id)).fetchone()
    return row[0] if row else None


def put_exact(tenant_id: str, version: int, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, knowledge_version, question, response) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(tenant_id, version, question), tenant_id, version, question, Jsonb(response)),
        )


def get_semantic(tenant_id: str, version: int, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s AND knowledge_version = %s "
            "ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector, tenant_id, version, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(tenant_id: str, version: int, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO semantic_cache (tenant_id, knowledge_version, question, embedding, response) "
            "VALUES (%s, %s, %s, %s::vector, %s)",
            (tenant_id, version, question, db.vector_literal(embedding), Jsonb(response)),
        )


def advance_version(tenant_id: str) -> int:
    """Avança a versão da base da empresa e apaga as respostas derivadas das versões anteriores."""
    with db.connect() as conn:
        version = conn.execute(
            "INSERT INTO knowledge_versions (tenant_id, version) VALUES (%s, 1) "
            "ON CONFLICT (tenant_id) DO UPDATE SET version = knowledge_versions.version + 1 RETURNING version",
            (tenant_id,),
        ).fetchone()[0]
        conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s AND knowledge_version < %s", (tenant_id, version))
        conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s AND knowledge_version < %s", (tenant_id, version))
    return version
