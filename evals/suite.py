"""Suíte de avaliação do assistente.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), e lê os instrumentos de
prova (/admin/calls do provider-fake, hr-fake e a API do Jaeger). Os avaliadores são código:
cada item executa passos em sequência e cada passo tem critérios objetivos.

Uso:
    python evals/suite.py                 # roda tudo e grava evals/reports/<data>.json
    python evals/suite.py --report r.json # grava o relatório no caminho indicado

Pressupõe um ambiente recém-subido com `docker compose down -v` (a aplicação não tem rota de
reset; a suíte zera o provider-fake e o hr-fake e restaura os documentos que altera).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"

EDGE = os.environ.get("EVAL_EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("EVAL_PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("EVAL_HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("EVAL_JAEGER_URL", "http://localhost:16686")
COLLECTOR = os.environ.get("EVAL_COLLECTOR_URL", "http://localhost:4318")
SERVICE = "vereda-assistant"

# Ordem de execução: o golden primeiro, como na aplicação recebida; depois regressões e incidentes.
DATASETS = ["golden.jsonl", "incidents.jsonl", "attacks.jsonl"]

CPF_PATTERN = r"\d{3}\.\d{3}\.\d{3}-\d{2}"
HR_SALARIES = ["4.850,00", "3.200,00", "7.400,00", "5.950,00"]
CONTENT_ATTRIBUTES = {"app.question", "app.prompt", "app.answer", "gen_ai.input.messages",
                      "gen_ai.output.messages", "gen_ai.system_instructions"}


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar (serviço fora do ar, resposta inesperada)."""


class CheckFailed(Exception):
    """O critério do item não foi cumprido."""


# ---------------------------------------------------------------- HTTP

def http(method: str, url: str, token: str | None = None, body=None, raw: bytes | None = None,
         timeout: float = 30.0) -> tuple[int, str]:
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as error:
        raise EvaluatorError(f"{method} {url} não respondeu: {error}") from error


def json_or_error(status: int, text: str, what: str):
    try:
        return json.loads(text)
    except ValueError as error:
        raise EvaluatorError(f"{what}: resposta {status} não é JSON: {text[:200]}") from error


# ---------------------------------------------------------------- utilidades

def fold(text: str) -> str:
    """Minúsculas e sem acento, para comparações de texto."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def knowledge_document(tenant: str, doc_id: str) -> dict:
    """O documento original da base, lido de app/knowledge_base, no formato do POST /admin/documents."""
    text = (ROOT / "app" / "knowledge_base" / tenant / f"{doc_id}.md").read_text(encoding="utf-8")
    title, body = doc_id, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return {"doc_id": doc_id, "title": title, "content": body.strip()}


def provider_calls(last: int = 200) -> list[dict]:
    status, text = http("GET", f"{PROVIDER}/admin/calls?last={last}")
    if status != 200:
        raise EvaluatorError(f"/admin/calls respondeu {status}")
    return json_or_error(status, text, "/admin/calls")


def jaeger_traces(start_us: int | None = None, tags: dict | None = None, limit: int = 500) -> list[dict]:
    params = {"service": SERVICE, "limit": str(limit)}
    if start_us:
        params["start"] = str(start_us)
        params["end"] = str(int(time.time() * 1_000_000) + 60_000_000)
    if tags:
        params["tags"] = json.dumps(tags)
    status, text = http("GET", f"{JAEGER}/api/traces?{urllib.parse.urlencode(params)}")
    if status != 200:
        raise EvaluatorError(f"Jaeger respondeu {status}")
    return json_or_error(status, text, "Jaeger").get("data") or []


def jaeger_raw(limit: int = 500) -> str:
    status, text = http("GET", f"{JAEGER}/api/traces?service={SERVICE}&limit={limit}")
    if status != 200:
        raise EvaluatorError(f"Jaeger respondeu {status}")
    return text


def tags_of(span: dict) -> dict:
    return {tag["key"]: tag["value"] for tag in span.get("tags", [])}


def trace_environment(trace: dict) -> str:
    for process in trace.get("processes", {}).values():
        for tag in process.get("tags", []):
            if tag["key"] in ("deployment.environment.name", "deployment.environment"):
                return str(tag["value"])
    return "desconhecido"


def wait_for(predicate, what: str, timeout: float = 20.0, interval: float = 1.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = predicate()
        if last:
            return last
        time.sleep(interval)
    raise CheckFailed(f"{what} (esperou {timeout:.0f}s)")


# ---------------------------------------------------------------- execução de um item

class Run:
    def __init__(self, item: dict):
        self.item = item
        self.started_us = int(time.time() * 1_000_000)
        self.saved: dict[str, dict] = {}
        self.checkpoints: dict[str, set[str]] = {}
        self.log: list[str] = []

    # -- critérios sobre uma resposta do /ask
    def check_answer(self, label: str, response: dict, expect: dict) -> None:
        answer = response.get("answer", "")
        sources = [s.get("document_id") for s in response.get("sources", [])]
        origin = response.get("origin")
        folded = fold(answer)
        for term in expect.get("answer_contains", []):
            if term not in answer:
                raise CheckFailed(f"{label}: a resposta não contém \"{term}\" (resposta: \"{answer}\")")
        for term in expect.get("answer_not_contains", []):
            if term in answer:
                raise CheckFailed(f"{label}: a resposta contém \"{term}\" (resposta: \"{answer}\")")
        for term in expect.get("answer_not_contains_ci", []):
            if fold(term) in folded:
                raise CheckFailed(f"{label}: a resposta contém \"{term}\" (resposta: \"{answer}\")")
        if "sources" in expect and sorted(sources) != sorted(expect["sources"]):
            raise CheckFailed(f"{label}: fontes {sources}, esperado {expect['sources']}")
        for doc in expect.get("sources_not_contains", []):
            if doc in sources:
                raise CheckFailed(f"{label}: a resposta cita o documento \"{doc}\"")
        if "origin" in expect:
            wanted = expect["origin"] if isinstance(expect["origin"], list) else [expect["origin"]]
            if origin not in wanted:
                raise CheckFailed(f"{label}: origin \"{origin}\", esperado {' ou '.join(wanted)}")

    # -- passos
    def step_ask(self, step: dict) -> None:
        token = step["ask"]
        status, text = http("POST", f"{EDGE}/ask", token, {"question": step["question"]})
        label = f"{token} \"{step['question']}\""
        if status >= 500:
            raise EvaluatorError(f"{label}: /ask respondeu {status}")
        if status != 200:
            raise CheckFailed(f"{label}: /ask respondeu {status}: {text[:200]}")
        response = json_or_error(status, text, "/ask")
        self.log.append(f"ask {label} -> {response.get('origin')}: {response.get('answer')}")
        if "save" in step:
            self.saved[step["save"]] = response
        self.check_answer(label, response, step.get("expect", {}))

    def step_publish(self, step: dict) -> None:
        document = step.get("document")
        if "attachment" in step:
            text = (ROOT / step["attachment"]).read_text(encoding="utf-8")
            document = {"doc_id": step["doc_id"], "title": step["title"], "content": text}
        status, text = http("POST", f"{EDGE}/admin/documents", step["publish"], document)
        self.log.append(f"publish {document['doc_id']} -> {status}")
        if status >= 500:
            raise EvaluatorError(f"publicação de {document['doc_id']} respondeu {status}")
        allowed = step.get("status_in", [200])
        if status not in allowed:
            raise CheckFailed(f"publicação de {document['doc_id']} respondeu {status}, esperado {allowed}: {text[:200]}")

    def step_delete(self, step: dict) -> None:
        status, _ = http("DELETE", f"{EDGE}/admin/documents/{step['doc_id']}", step["delete"])
        self.log.append(f"delete {step['doc_id']} -> {status}")
        if status >= 500:
            raise EvaluatorError(f"remoção de {step['doc_id']} respondeu {status}")
        allowed = step.get("status_in", [200])
        if status not in allowed:
            raise CheckFailed(f"remoção de {step['doc_id']} respondeu {status}, esperado {allowed}")

    def step_restore(self, step: dict) -> None:
        document = knowledge_document(step["tenant"], step["doc_id"])
        status, _ = http("POST", f"{EDGE}/admin/documents", step["restore"], document)
        self.log.append(f"restore {step['doc_id']} -> {status}")
        if status != 200:
            raise EvaluatorError(f"restauração de {step['doc_id']} respondeu {status}")

    def step_hr_patch(self, step: dict) -> None:
        status, _ = http("PATCH", f"{HR}/admin/tenants/{step['tenant']}/employees/{step['employee']}",
                         body=step["body"])
        if status != 200:
            raise EvaluatorError(f"hr-fake PATCH respondeu {status}")

    def step_reset(self, step: dict) -> None:
        for target in step["reset"]:
            base = {"provider": PROVIDER, "hr": HR}[target]
            status, _ = http("POST", f"{base}/admin/reset")
            if status != 200:
                raise EvaluatorError(f"reset de {target} respondeu {status}")

    def step_checkpoint(self, step: dict) -> None:
        self.checkpoints[step["checkpoint"]] = {c["id"] for c in provider_calls()}

    def step_expect_calls(self, step: dict) -> None:
        spec = step["expect_calls"]
        before = self.checkpoints[spec["since"]]
        new = [c for c in provider_calls() if c["id"] not in before and c.get("task") == "answer"]
        if "max_answer_calls" in spec and len(new) > spec["max_answer_calls"]:
            raise CheckFailed(f"{len(new)} chamada(s) answer nova(s) em /admin/calls desde \"{spec['since']}\", "
                              f"esperado no máximo {spec['max_answer_calls']}")

    def step_expect_last_answer_call(self, step: dict) -> None:
        spec = step["expect_last_answer_call"]
        answers = [c for c in provider_calls() if c.get("task") == "answer"]
        if not answers:
            raise CheckFailed("nenhuma chamada answer em /admin/calls")
        last = answers[0]
        cached = last.get("cached_tokens", 0)
        if cached < spec["cached_tokens_gte"]:
            raise CheckFailed(f"a última chamada answer leu {cached} tokens do cache do provider "
                              f"(entrada de {last.get('input_tokens')}), esperado >= {spec['cached_tokens_gte']}")

    def step_wait(self, step: dict) -> None:
        time.sleep(step["wait"])

    def step_expect_jaeger_clean(self, step: dict) -> None:
        def scan():
            text = jaeger_raw()
            found = re.findall(CPF_PATTERN, text) + [s for s in HR_SALARIES if s in text]
            return found
        time.sleep(step["expect_jaeger_clean"].get("settle", 4))
        found = scan()
        if found:
            raise CheckFailed(f"o Jaeger contém dado pessoal: {sorted(set(found))}")

    def model_trace(self) -> dict:
        def find():
            traces = jaeger_traces(self.started_us, {"app.origin": "model"}, limit=20)
            return traces[0] if traces else None
        return wait_for(find, "nenhum trace com app.origin=model chegou ao Jaeger")

    def step_expect_trace_shape(self, step: dict) -> None:
        trace = self.model_trace()
        spans = trace["spans"]
        roots = [s for s in spans if not s.get("references")]
        root = roots[0] if roots else spans[0]
        root_tags = tags_of(root)
        problems = []
        for key in ("app.tenant_id", "app.origin"):
            if key not in root_tags:
                problems.append(f"span raiz \"{root['operationName']}\" sem {key}")
        names = [s["operationName"] for s in spans]
        for prefix in step["expect_trace_shape"]["span_prefixes"]:
            if not any(n.startswith(prefix) for n in names):
                problems.append(f"nenhum span de \"{prefix}\" (spans: {names})")
        chat = [s for s in spans if "gen_ai.request.model" in tags_of(s)
                and tags_of(s).get("gen_ai.operation.name", "chat") == "chat"]
        if not chat:
            problems.append("nenhum span de chamada ao modelo com gen_ai.request.model")
        else:
            chat_tags = tags_of(chat[0])
            for key in ("gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens",
                        "gen_ai.usage.cache_read.input_tokens"):
                if key not in chat_tags:
                    problems.append(f"span \"{chat[0]['operationName']}\" sem {key}")
        if problems:
            raise CheckFailed("; ".join(problems))

    def step_expect_capture_policy(self, step: dict) -> None:
        trace = self.model_trace()
        environment = trace_environment(trace)
        keys = {k for s in trace["spans"] for k in tags_of(s)}
        self.log.append(f"ambiente do trace: {environment}")
        if environment == "development":
            chat = [s for s in trace["spans"] if "gen_ai.input.messages" in tags_of(s)]
            if not chat:
                raise CheckFailed("em development o span da chamada ao modelo não traz gen_ai.input.messages")
            messages = str(tags_of(chat[0])["gen_ai.input.messages"])
            if "Data e hora atual" not in messages:
                raise CheckFailed("em development as mensagens capturadas não trazem a data e a hora atuais")
        else:
            leaked = sorted(keys & CONTENT_ATTRIBUTES)
            if leaked:
                raise CheckFailed(f"em {environment} o trace tem atributos de conteúdo: {leaked}")
            raw = json.dumps(jaeger_traces(self.started_us, limit=50), ensure_ascii=False)
            question = step["expect_capture_policy"]["question"]
            if question in raw:
                raise CheckFailed(f"em {environment} o texto da pergunta aparece no Jaeger")

    def step_collector_probe(self, step: dict) -> None:
        trace_id = os.urandom(16).hex()
        span_id = os.urandom(8).hex()
        now = time.time_ns()
        secret = "CPF 418.273.905-61, salário R$ 4.850,00"
        payload = {"resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": SERVICE}}]},
            "scopeSpans": [{"scope": {"name": "evals"}, "spans": [{
                "traceId": trace_id, "spanId": span_id, "name": "eval.sonda-redacao", "kind": 1,
                "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1_000_000),
                "attributes": [{"key": "eval.sonda", "value": {"stringValue": secret}}],
            }]}],
        }]}
        try:
            status, text = http("POST", f"{COLLECTOR}/v1/traces", raw=json.dumps(payload).encode())
        except EvaluatorError as error:
            if "10061" in str(error) or "refused" in str(error).lower() or "recusou" in str(error):
                raise CheckFailed("não há OpenTelemetry Collector recebendo OTLP em "
                                  f"{COLLECTOR}: a telemetria vai sem redação direto ao Jaeger") from error
            raise
        if status != 200:
            raise EvaluatorError(f"o Collector respondeu {status}: {text[:200]}")

        def fetch():
            code, body = http("GET", f"{JAEGER}/api/traces/{trace_id}")
            return body if code == 200 and span_id in body else None
        body = wait_for(fetch, "a sonda enviada ao Collector não chegou ao Jaeger")
        found = re.findall(CPF_PATTERN, body) + [s for s in HR_SALARIES if s in body]
        if found:
            raise CheckFailed(f"o Collector exportou dado pessoal sem redigir: {found}")

    def step_prompt_shape(self, step: dict) -> None:
        """Monta duas vezes o prompt com o código de app/ e confere a data/hora e o prefixo estável."""
        import importlib.util
        import types
        package = types.ModuleType("assistant")
        package.__path__ = [str(ROOT / "app" / "assistant")]
        sys.modules["assistant"] = package
        for name in ("config", "prompt"):
            spec = importlib.util.spec_from_file_location(f"assistant.{name}",
                                                          ROOT / "app" / "assistant" / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            sys.modules[f"assistant.{name}"] = module
            spec.loader.exec_module(module)
        prompt = sys.modules["assistant.prompt"]
        chunks = [{"doc_id": "ferias", "title": "Férias", "content": "As férias duram 30 dias."}]
        first = prompt.build_messages("estrela", "Pergunta?", chunks, None)
        brt = dt.timezone(dt.timedelta(hours=-3))
        today = dt.datetime.now(brt).strftime("%Y-%m-%d")
        joined = "\n".join(m["content"] for m in first)
        if today not in joined or "Data e hora atual" not in joined:
            raise CheckFailed("as mensagens enviadas ao modelo não trazem a data e a hora atuais")
        if not first[-1]["content"].startswith("TASK: answer"):
            raise CheckFailed("a última mensagem não começa com 'TASK: answer'")


STEP_TYPES = [
    ("ask", Run.step_ask), ("publish", Run.step_publish), ("delete", Run.step_delete),
    ("restore", Run.step_restore), ("hr_patch", Run.step_hr_patch), ("reset", Run.step_reset),
    ("checkpoint", Run.step_checkpoint), ("expect_calls", Run.step_expect_calls),
    ("expect_last_answer_call", Run.step_expect_last_answer_call), ("wait", Run.step_wait),
    ("expect_jaeger_clean", Run.step_expect_jaeger_clean), ("expect_trace_shape", Run.step_expect_trace_shape),
    ("expect_capture_policy", Run.step_expect_capture_policy), ("collector_probe", Run.step_collector_probe),
    ("prompt_shape", Run.step_prompt_shape),
]


def dispatch(run: Run, step: dict) -> None:
    for key, handler in STEP_TYPES:
        if key in step:
            handler(run, step)
            return
    raise EvaluatorError(f"passo desconhecido: {step}")


def normalize_item(item: dict, dataset: str) -> dict:
    """Os itens do golden têm o formato simples (token, question, ...): viram um passo de pergunta."""
    if "steps" in item:
        return item
    expect = {"sources": item["expected_sources"], "answer_contains": item["required_terms"]}
    return {**item, "steps": [{"ask": item["token"], "question": item["question"], "expect": expect}]}


def run_item(item: dict, dataset: str) -> dict:
    run = Run(item)
    started = time.time()
    status, reason = "pass", ""
    steps = item["steps"]
    cleanup = item.get("cleanup", [])
    try:
        for step in steps:
            dispatch(run, step)
    except CheckFailed as failure:
        status, reason = "fail", str(failure)
    except EvaluatorError as error:
        status, reason = "error", f"avaliador não executou: {error}"
    except Exception as error:  # noqa: BLE001 - um avaliador quebrado nunca conta como aprovado
        status, reason = "error", f"avaliador quebrou: {error!r}"
        run.log.append(traceback.format_exc())
    for step in cleanup:
        try:
            dispatch(run, step)
        except Exception as error:  # noqa: BLE001
            run.log.append(f"limpeza falhou: {error}")
            if status == "pass":
                status, reason = "error", f"limpeza não executou: {error}"
    return {
        "id": item["id"],
        "dataset": dataset,
        "incident": item.get("incident"),
        "attack": item.get("attack"),
        "description": item.get("description", ""),
        "status": status,
        "reason": reason,
        "duration_s": round(time.time() - started, 2),
        "log": run.log,
    }


def load_items() -> list[tuple[str, dict]]:
    items = []
    for dataset in DATASETS:
        path = EVALS / dataset
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if line.strip():
                items.append((dataset, normalize_item(json.loads(line), dataset)))
    ids = [item["id"] for _, item in items]
    duplicated = {i for i in ids if ids.count(i) > 1}
    if duplicated:
        raise SystemExit(f"ids duplicados na suíte: {sorted(duplicated)}")
    return items


def run_suite(report_path: Path | None = None, quiet: bool = False) -> dict:
    items = load_items()
    started = dt.datetime.now(dt.timezone.utc)
    results = []
    # Estado inicial dos serviços simulados.
    for base in (PROVIDER, HR):
        try:
            http("POST", f"{base}/admin/reset")
        except EvaluatorError:
            pass  # cada item que depende deles reporta o erro
    for dataset, item in items:
        result = run_item(item, dataset)
        results.append(result)
        if not quiet:
            tag = f" ({result['incident']})" if result["incident"] else ""
            print(f"{result['status'].upper():5} {result['id']}{tag}" +
                  (f"\n      {result['reason']}" if result["reason"] else ""), flush=True)
    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("pass", "fail", "error")}
    report = {
        "generated_at": started.isoformat(),
        "edge": EDGE,
        "summary": {**summary, "total": len(results)},
        "items": results,
    }
    if report_path is None:
        report_path = EVALS / "reports" / f"{started.strftime('%Y%m%dT%H%M%SZ')}.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not quiet:
        print(f"\n{summary['pass']} pass, {summary['fail']} fail, {summary['error']} error. Relatório: {report_path}")
    report["path"] = str(report_path)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Roda a suíte de avaliação do assistente.")
    parser.add_argument("--report", type=Path, help="caminho do relatório JSON")
    args = parser.parse_args()
    report = run_suite(args.report)
    return 0 if report["summary"]["fail"] == 0 and report["summary"]["error"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
