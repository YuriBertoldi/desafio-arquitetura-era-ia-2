"""Traces da aplicação, exportados por OTLP/HTTP para o OpenTelemetry Collector (ADR-0006).

A aplicação só fala com o Collector; quem exporta para o Jaeger é ele, depois de redigir CPF e
salário. A captura de conteúdo (pergunta, mensagens, resposta) depende de config.CAPTURE_CONTENT,
que só é verdadeiro em APP_ENV=development.
"""

import json

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config


def setup() -> None:
    resource = Resource.create({"service.name": config.OTEL_SERVICE_NAME,
                                "deployment.environment.name": config.APP_ENV})
    provider = TracerProvider(resource=resource)
    exporter = OTLPSpanExporter(endpoint=f"{config.OTEL_EXPORTER_OTLP_ENDPOINT}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter, schedule_delay_millis=1000))
    trace.set_tracer_provider(provider)


tracer = trace.get_tracer("assistant")


def capture(span: trace.Span, key: str, value) -> None:
    """Grava um atributo de conteúdo só quando a política do ambiente permite."""
    if not config.CAPTURE_CONTENT:
        return
    span.set_attribute(key, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))


def record_chat_usage(span: trace.Span, model: str, usage: dict) -> None:
    """Atributos da chamada ao modelo segundo as GenAI semantic conventions."""
    details = usage.get("prompt_tokens_details") or {}
    span.set_attribute("gen_ai.response.model", model)
    span.set_attribute("gen_ai.usage.input_tokens", int(usage.get("prompt_tokens", 0)))
    span.set_attribute("gen_ai.usage.output_tokens", int(usage.get("completion_tokens", 0)))
    span.set_attribute("gen_ai.usage.cache_read.input_tokens", int(details.get("cached_tokens", 0)))
