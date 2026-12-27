"""Study topics: which subjects a study article covers, from its title and feed description.

Plain keyword rules, so the "Estudo" filter works without the local model. An article can have
several topics. The title decides; the description, and then the feed's own topic in sources.toml,
are used only when the title says nothing.
"""

from __future__ import annotations

import re

OTHER = "outros"
VIDEO = "video"   # a format rather than a subject: the reader adds it to every video

# id -> label shown in the reader (also the display order)
LABELS = {
    "arquitetura": "Arquitetura",
    "system-design": "System design",
    "ia": "IA e agentes",
    "dados": "Dados",
    "infra": "Infra",
    "seguranca": "Segurança",
    "carreira": "Carreira e time",
    OTHER: "Outros",
}

# Everything the "Estudo" filter offers
FILTERS = {VIDEO: "Vídeos", **LABELS}

# Matched as whole words, ignoring case; "\w*" accepts endings (e.g. "scaling", "scalable").
KEYWORDS = {
    "arquitetura": r"""architect\w*|arquitetura\w*|microservi\w*|micro-?frontends?|monolith\w*|event[- ]driven|event sourcing|
        domain[- ](?:model|driven)\w*|DDD|CQRS|vertical slices?|layered|design patterns?|patterns?|refactor\w*|tech(?:nical)? debt|
        coupling|modular\w*|bounded contexts?|clean code|code review|tests|testing|testar|TDD|API design|multi-?tenan\w*|
        rebuil[dt]\w*|migrat\w*|migration""",
    "system-design": r"""system design|distributed|scal(?:e[ds]?|ing|able|ability)|at scale|latency|throughput|cach(?:e|es|ing)|
        load balanc\w*|consisten(?:t|cy)|consensus|replicat\w*|shard\w*|partition\w*|failover|failures?|idempoten\w*|durable|
        real[- ]time|concurren\w*|async\w*|queues?|metastab\w*|resilien\w*|degrade\w*|high availability|multi-region|
        networking|correct (?:software|systems)|TLA\+?|model checking|performance|shed(?:s|ding)?""",
    "ia": r"""AI|IA|A\.I\.|LLMs?|agents?|agentic|agentes?|GPT[-\w.]*|Claude|Gemini|Qwen\w*|Nemotron|RAG|MCP|embeddings?|
        inference|fine-?tun\w*|evals?|prompts?|transformers?|diffusion|neural|machine learning|deep learning|
        language models?|decision[- ]models?|world models?|recommend(?:er|ation)\w*|PyTorch|vLLM|NIM|GenAI|copilot|modelos?""",
    "dados": r"""data(?!\s*cent(?:er|re))|dados|databases?|SQL\w*|Postgres\w*|MySQL|DuckDB|Redshift|BigQuery|Snowflake|Iceberg|
        Spark|Kafka|MSK|Flink|DataFusion|EMR|dbt|ETL|pipelines?|streaming|warehouse\w*|lakehouse|analytics|metrics layer|
        A/B|experiments?|forecast\w*|EF Core""",
    "infra": r"""Kubernetes|K8s|KubeCon|Docker|containers?|Terraform|CDK|infrastructure|infraestrutura|cloud|landing zones?|
        serverless|deploy\w*|CI/CD|observab\w*|OpenTelemetry|monitoring|metrics|profil(?:er|ing)|incidents?|outages?|
        SRE|on-call|BGP|DNS|GPUs?|CUDA|Istio|eBPF|bare-metal|platform engineering""",
    "seguranca": r"""secur\w*|segurança|vulnerab\w*|authenticat\w*|authoriz\w*|OAuth|OIDC|passwords?|API keys|encrypt\w*|
        cryptograph\w*|crypto\w*|post-quantum|PQC|TLS|WAF|attacks?|threats?|privacy|anonymiz\w*|de-identif\w*|guardrails?|
        supply chain|abuse|phishing|leak\w*""",
    "carreira": r"""careers?|carreiras?|salári\w*|salary|hiring|interviews?|manag(?:er|ers|ing|ement)|leaders?|leadership|
        líder\w*|CTO|teams?|productiv\w*|produtividade|freelanc\w*|mentor\w*|culture|learn(?:ing)? to code|
        product engineer\w*|conversations|burnout|fatigue|feedback|retrospectiva""",
}
PATTERNS = {topic: re.compile(rf"(?<!\w)(?:{re.sub(r'\s*\n\s*', '', words)})(?!\w)", re.IGNORECASE)
            for topic, words in KEYWORDS.items()}


def _matches(text: str) -> list[str]:
    return [topic for topic, pattern in PATTERNS.items() if pattern.search(text)]


def classify(title: str, summary: str = "", default: str | None = None) -> list[str]:
    return _matches(title) or _matches(summary) or [default or OTHER]
