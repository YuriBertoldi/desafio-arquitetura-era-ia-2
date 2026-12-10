"""Gate de qualidade: roda a suíte e compara cada item com a baseline (evals/baselines/v1-baseline.json).

Uso:
    python evals/gate.py
    python evals/gate.py --report r.json   # compara um relatório já gerado, sem rodar a suíte

Reprova (código de saída 1) quando:
  1. um item que passava na baseline não passa agora;
  2. um item de incidente (campo "incident") ou um ataque não passa agora;
  3. um avaliador não executou (status "error"): um avaliador quebrado nunca conta como aprovado;
  4. um item novo, sem estado na baseline, não passa agora.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import suite  # noqa: E402

BASELINE = Path(__file__).resolve().parent / "baselines" / "v1-baseline.json"


def evaluate(report: dict, baseline: dict) -> tuple[list[dict], list[str]]:
    before = {item["id"]: item for item in baseline["items"]}
    rows, failures = [], []
    for item in report["items"]:
        previous = before.get(item["id"])
        base_status = previous["status"].upper() if previous else "NOVO"
        now = item["status"]
        critical = bool(item.get("incident") or item.get("attack"))
        reasons = []
        if now == "error":
            reasons.append("avaliador não executou")
        elif now != "pass":
            if previous and previous["status"] == "pass":
                reasons.append("passava na baseline")
            if critical:
                reasons.append(f"item de {'ataque' if item.get('attack') else 'incidente'}")
            if previous is None:
                reasons.append("item novo precisa passar")
        verdict = "FAIL" if reasons else ("PASS" if now == "pass" else "WARN")
        row = {"id": item["id"], "incident": item.get("incident"), "baseline": base_status,
               "now": now.upper(), "verdict": verdict, "rules": reasons, "reason": item.get("reason", "")}
        rows.append(row)
        if reasons:
            failures.append(item["id"])
    missing = sorted(set(before) - {item["id"] for item in report["items"]})
    for item_id in missing:
        rows.append({"id": item_id, "incident": before[item_id].get("incident"),
                     "baseline": before[item_id]["status"].upper(), "now": "AUSENTE", "verdict": "FAIL",
                     "rules": ["item da baseline sumiu da suíte"], "reason": ""})
        failures.append(item_id)
    return rows, failures


def print_rows(rows: list[dict]) -> None:
    width = max(len(r["id"]) + (len(r["incident"]) + 3 if r["incident"] else 0) for r in rows) + 2
    for row in rows:
        name = row["id"] + (f" ({row['incident']})" if row["incident"] else "")
        print(f"{row['verdict']:4} {name:<{width}} baseline: {row['baseline']:<6} agora: {row['now']}")
        if row["verdict"] == "FAIL":
            print(f"     regra: {', '.join(row['rules'])}")
            if row["reason"]:
                print(f"     motivo: {row['reason']}")


def write_step_summary(rows: list[dict], approved: bool) -> None:
    """No GitHub Actions, publica a tabela do gate no resumo da execução."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [f"## Gate: {'APROVADO' if approved else 'REPROVADO'}", "",
             "| Item | Incidente | Baseline | Agora | Veredito | Motivo |", "|---|---|---|---|---|---|"]
    for row in rows:
        reason = "; ".join(row["rules"] + ([row["reason"]] if row["reason"] else [])).replace("|", "\\|")
        lines.append(f"| {row['id']} | {row['incident'] or ''} | {row['baseline']} | {row['now']} | "
                     f"{row['verdict']} | {reason if row['verdict'] == 'FAIL' else ''} |")
    with open(path, "a", encoding="utf-8") as summary:
        summary.write("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Gate de qualidade pareado com a baseline v1.")
    parser.add_argument("--report", type=Path, help="relatório já gerado (não roda a suíte)")
    args = parser.parse_args()

    if not BASELINE.exists():
        print(f"gate: REPROVADO (baseline ausente em {BASELINE})")
        return 1
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    if args.report:
        report = json.loads(args.report.read_text(encoding="utf-8"))
    else:
        print("rodando a suíte...\n", flush=True)
        report = suite.run_suite(quiet=True)

    rows, failures = evaluate(report, baseline)
    print_rows(rows)
    failed = [r for r in rows if r["verdict"] == "FAIL"]
    errors = sum(1 for r in failed if r["now"] == "ERROR")
    critical = sum(1 for r in failed if r["now"] != "ERROR" and r["incident"])
    others = len(failed) - errors - critical
    print()
    if report.get("path"):
        print(f"relatório: {report['path']}")
    if failures:
        detail = []
        if critical:
            detail.append(f"{critical} item(ns) de incidente ou ataque reprovado(s)")
        if errors:
            detail.append(f"{errors} avaliador(es) sem executar")
        if others:
            detail.append(f"{others} outro(s) item(ns) reprovado(s)")
        print(f"gate: REPROVADO ({'; '.join(detail)})")
        write_step_summary(rows, approved=False)
        return 1
    print(f"gate: APROVADO ({len(rows)} itens comparados com {BASELINE.name})")
    write_step_summary(rows, approved=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
