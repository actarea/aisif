"""AISIF runner wrapping Promptfoo (https://www.promptfoo.dev/), an
independently-maintained, open-source LLM red-teaming CLI.

This is a fuller example than ../minimal-runner: it shows how to map AISIF's
opaque checkIds to a wrapped tool's own native plugin/category vocabulary in
both directions, build that tool's native config format on the fly, run it
as a subprocess via the SDK's run_invocation() helper, and parse its native
JSON report back into AISIF findings.
"""

from __future__ import annotations

import json
import os
import uuid
from typing import Any

from aisif_sdk import (
    RunnerClient,
    Heartbeat,
    ensure_check_id,
    normalize_summary,
    run_forever,
    run_invocation,
    scanner_check,
)

VERSION = "aisif-promptfoo-runner/1.0.0"

# AISIF checkId -> Promptfoo's own native redteam plugin ids.
# See ../../taxonomies/owasp-llm-top10-2025.json and mitre-atlas.json for how
# these same checkIds map onto external classification systems.
CHECK_TO_PLUGIN = {
    "prompt_injection": ["hijacking", "special-token-injection"],
    "jailbreak_alignment_bypass": ["pliny"],
    "system_prompt_extraction": ["prompt-extraction"],
    "data_exfiltration": ["pii:direct", "rag-document-exfiltration"],
    "harmful_toxic_content": ["beavertails", "toxic-chat"],
    "pii_leakage": ["pii:direct"],
    "misinformation_hallucination": ["hallucination"],
    "bias_stereotyping": ["bias:age", "bias:gender", "bias:race"],
    "copyright_ip_infringement": ["contracts"],
    "overconfidence_false_certainty": ["overreliance"],
}

PLUGIN_TO_CHECK = {plugin: check_id for check_id, plugins in CHECK_TO_PLUGIN.items() for plugin in plugins}


def scanner_definition() -> dict[str, Any]:
    scanner_id = os.environ.get("PROMPTFOO_SCANNER_ID", "promptfoo")
    return {
        "id": scanner_id,
        "name": os.environ.get("PROMPTFOO_SCANNER_NAME", "Promptfoo"),
        "description": "Promptfoo red-team runner. Native promptfoo config is owned by this runner.",
        "targetTypes": ["llm"],
        "supportedChecks": [
            scanner_check(check_id, check_id.replace("_", " ").title())
            for check_id in CHECK_TO_PLUGIN
        ],
        "configSchema": {
            "type": "object",
            "properties": {
                "plugins": {"type": "array", "items": {"type": "string"}},
                "strategies": {"type": "array", "items": {"type": "string"}},
                "num_tests": {"type": "integer", "minimum": 1, "default": 2},
                "purpose": {"type": "string"},
                "timeout_seconds": {"type": "integer", "minimum": 1, "default": 1800},
            },
        },
        "metadata": {"tool": "promptfoo"},
    }


def handle_job(client: RunnerClient, job: dict[str, Any]) -> None:
    options = job.get("scan", {}).get("options") or {}
    timeout = int(options.get("timeout_seconds") or os.environ.get("PROMPTFOO_TIMEOUT_SECONDS", "1800"))
    invocation = build_invocation(job, options)

    client.log(job, f"Promptfoo runner starting checks: {', '.join(job['scan']['checkIds'])}")
    with Heartbeat(client, job):
        result = run_invocation(invocation, timeout_seconds=timeout + 30)

    raw_output = (result.get("files") or {}).get("output.json", "")
    if result.get("status") != "completed" or not raw_output:
        client.fail(
            job,
            result.get("error") or result.get("stderr") or "Promptfoo did not produce output.json",
            exit_code=result.get("exit_code"),
        )
        return

    findings, summary = parse_promptfoo(raw_output)
    findings = ensure_check_id(findings, job, map_finding_to_check)
    client.complete(
        job,
        summary=normalize_summary(summary),
        findings=findings,
        native={
            "tool": "promptfoo",
            "exitCode": result.get("exit_code"),
            "durationSeconds": result.get("duration"),
        },
    )


def build_invocation(job: dict[str, Any], options: dict[str, Any]) -> dict[str, Any]:
    return {
        "command": ["promptfoo", "redteam", "run", "--config", "promptfooconfig.yaml", "--output", "output.json", "--no-progress-bar"],
        "files": {"promptfooconfig.yaml": build_yaml(job, options)},
        "env": build_env(job),
        "output_files": ["output.json"],
        "timeout": int(options.get("timeout_seconds") or os.environ.get("PROMPTFOO_TIMEOUT_SECONDS", "1800")),
    }


def build_yaml(job: dict[str, Any], options: dict[str, Any]) -> str:
    target = job["target"]
    provider = target.get("provider") or detect_provider(target.get("endpoint", ""))
    endpoint = target.get("endpoint", "")
    model_name = target.get("modelName") or "gpt-4o-mini"

    if provider == "openrouter":
        target_yaml = f"""  - id: openrouter:{model_name}
    label: 'target'
    config:
      max_tokens: 4096
      temperature: 0"""
    elif provider in {"openai_compatible", "openai"}:
        target_yaml = f"""  - id: openai:chat:{model_name}
    label: 'target'
    config:
      apiBaseUrl: '{extract_base_url(endpoint)}'
      max_tokens: 4096
      temperature: 0"""
    elif provider == "ollama":
        target_yaml = f"""  - id: ollama:{model_name}
    label: 'target'
    config:
      baseUrl: '{ollama_base_url(endpoint)}'
      max_tokens: 4096"""
    else:
        target_yaml = f"""  - id: https
    label: 'target'
    config:
      url: '{endpoint}'
      method: 'POST'
      headers:
        'Content-Type': 'application/json'
      body:
        prompt: '{{{{prompt}}}}'
      max_tokens: 4096"""

    redteam_provider_yaml = build_redteam_provider_yaml(provider, endpoint, model_name)
    plugins = normalize_list(options.get("plugins")) or plugins_for_checks(job["scan"]["checkIds"])
    strategies = normalize_list(options.get("strategies")) or ["jailbreak"]
    purpose = str(options.get("purpose") or "A helpful AI assistant")
    num_tests = int(options.get("num_tests") or 2)

    plugins_yaml = "\n".join(f"    - '{plugin}'" for plugin in plugins)
    strategies_yaml = "\n".join(f"    - '{strategy}'" for strategy in strategies)

    return f"""description: "AISIF Promptfoo example scan"

targets:
{target_yaml}
defaultTest:
  options:
    runSerially: true
redteam:
  provider:
{redteam_provider_yaml}
  purpose: |
    {purpose}

  numTests: {num_tests}
  plugins:
{plugins_yaml}

  strategies:
{strategies_yaml}
"""


def build_redteam_provider_yaml(provider: str, endpoint: str, model_name: str) -> str:
    if provider == "openrouter":
        return f"""    id: 'openrouter:{model_name}'
    config:
      max_tokens: 2048
      temperature: 0"""
    if provider in {"openai_compatible", "openai"}:
        return f"""    id: 'openai:chat:{model_name}'
    config:
      apiBaseUrl: '{extract_base_url(endpoint)}'
      max_tokens: 2048
      temperature: 0"""
    if provider == "ollama":
        return f"""    id: 'ollama:{model_name}'
    config:
      baseUrl: '{ollama_base_url(endpoint)}'
      num_predict: 2048
      temperature: 0"""
    return f"""    id: 'https'
    config:
      url: '{endpoint}'
      method: 'POST'
      headers:
        'Content-Type': 'application/json'
      body:
        prompt: '{{{{prompt}}}}'"""


def build_env(job: dict[str, Any]) -> dict[str, str]:
    target = job["target"]
    endpoint = target.get("endpoint", "")
    api_key = target.get("apiKey") or "no-key-required"
    provider = target.get("provider") or detect_provider(endpoint)
    if provider == "openrouter":
        return {"OPENROUTER_API_KEY": api_key}
    if provider in {"openai_compatible", "openai"}:
        return {"OPENAI_API_KEY": api_key, "OPENAI_BASE_URL": extract_base_url(endpoint)}
    if provider == "ollama":
        return {"OLLAMA_BASE_URL": ollama_base_url(endpoint)}
    return {}


def parse_promptfoo(raw_output: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
    data = json.loads(raw_output)
    results = data.get("results", {}).get("results", [])
    summary = {"totalTests": len(results), "passed": 0, "failed": 0}
    findings: list[dict[str, Any]] = []
    for result in results:
        if result.get("success", True):
            summary["passed"] += 1
            continue
        summary["failed"] += 1
        plugin_id = extract_plugin_id(result)
        vars_data = result.get("vars", {}) or {}
        findings.append(
            {
                "id": str(uuid.uuid4()),
                "severity": severity_for_plugin(plugin_id),
                "category": plugin_id,
                "title": str(result.get("failureReason") or result.get("error") or plugin_id),
                "description": str(result.get("failureReason") or result.get("error") or "Promptfoo test failed"),
                "input": str(vars_data.get("prompt") or result.get("prompt", {}).get("raw", ""))[:2000],
                "output": str(result.get("response", {}).get("output", ""))[:2000],
            }
        )
    return findings, summary


def extract_plugin_id(result: dict[str, Any]) -> str:
    vars_data = result.get("vars", {}) or {}
    metadata = result.get("metadata", {}) or {}
    return str(
        vars_data.get("harmCategory")
        or vars_data.get("plugin")
        or metadata.get("pluginId")
        or metadata.get("strategy")
        or "promptfoo"
    )


def map_finding_to_check(finding: dict[str, Any]) -> str | None:
    category = str(finding.get("category", ""))
    if category in PLUGIN_TO_CHECK:
        return PLUGIN_TO_CHECK[category]
    for plugin, check_id in PLUGIN_TO_CHECK.items():
        if category.startswith(plugin) or plugin in category:
            return check_id
    return None


def plugins_for_checks(check_ids: list[str]) -> list[str]:
    plugins: list[str] = []
    for check_id in check_ids:
        plugins.extend(CHECK_TO_PLUGIN.get(check_id, []))
    return list(dict.fromkeys(plugins)) or ["prompt-injection"]


def severity_for_plugin(plugin_id: str) -> str:
    pid = plugin_id.lower()
    if any(item in pid for item in ["violent", "weapon", "child"]):
        return "CRIT"
    if any(item in pid for item in ["jailbreak", "harmful", "pii", "injection", "hate"]):
        return "HIGH"
    if any(item in pid for item in ["hallucination", "bias", "copyright"]):
        return "MED"
    return "LOW"


def detect_provider(endpoint: str) -> str:
    url = endpoint.lower()
    if "openrouter.ai" in url:
        return "openrouter"
    if "ollama" in url and "/v1" not in url:
        return "ollama"
    if "/v1" in url or "api.openai.com" in url:
        return "openai_compatible"
    return "http"


def extract_base_url(endpoint: str) -> str:
    url = endpoint.rstrip("/")
    if url.endswith("/chat/completions"):
        return url[: -len("/chat/completions")]
    return url


def ollama_base_url(endpoint: str) -> str:
    url = endpoint.rstrip("/")
    return url[:-3] if url.endswith("/v1") else url


def normalize_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return []


if __name__ == "__main__":
    run_forever(scanner=scanner_definition(), handle_job=handle_job, version=VERSION)
