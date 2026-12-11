"""Demo app, compose wiring, workflow YAML, and README link integrity."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load_demo_app() -> Any:
    pytest.importorskip("fastapi")
    path = REPO / "examples" / "demo_app.py"
    spec = importlib.util.spec_from_file_location("demo_app", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def client() -> Any:
    from fastapi.testclient import TestClient

    module = _load_demo_app()
    test_client = TestClient(module.create_app())
    test_client.post("/demo/reset")
    return test_client


def test_healthz_and_demo_page(client: Any) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}
    page = client.get("/demo")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    assert "Multi-turn session routing" in page.text
    assert "Hotspot burst" in page.text
    assert "MCP 2026-07-28 tool call" in page.text


def test_session_turns_are_sticky_and_then_hit(client: Any) -> None:
    first = client.post("/demo/session-turn", json={}).json()
    second = client.post("/demo/session-turn", json={"session_id": first["session_id"]}).json()
    assert first["cache_hit"] is False  # cold worker: full prefill
    assert second["worker"] == first["worker"]  # sticky affinity pin
    assert second["cache_hit"] is True  # warm prefix resident
    assert second["cached_prefix_tokens"] > 0
    assert second["turn"] == first["turn"] + 1


def test_hotspot_burst_spills_across_workers(client: Any) -> None:
    out = client.post("/demo/hotspot", json={"turns": 100}).json()
    assert out["turns"] == 100
    assert sum(out["distribution"].values()) == 100
    assert len(out["distribution"]) >= 2
    assert out["spillover_events"] > 0
    assert out["distribution"][out["primary_worker"]] < 100


def test_mcp_call_headers_and_result(client: Any) -> None:
    out = client.post(
        "/demo/mcp-call", json={"tool": "math_eval", "arguments": {"expression": "2+3*4"}}
    ).json()
    assert out["validation_ok"] is True
    assert out["headers"]["Mcp-Method"] == "tools/call"
    assert out["headers"]["Mcp-Name"] == "math_eval"
    assert out["headers"]["MCP-Protocol-Version"] == "2026-07-28"
    assert "14" in out["response"]["result"]["content"][0]["text"]


def test_mcp_schema_validation_error_surfaces(client: Any) -> None:
    out = client.post("/demo/mcp-call", json={"tool": "math_eval", "arguments": {}}).json()
    assert out["validation_ok"] is False
    assert "expression" in out["error"]
    assert out["headers"]["Mcp-Name"] == "math_eval"


def test_mcp_mrtr_approval_round_trip_via_demo(client: Any) -> None:
    first = client.post(
        "/demo/mcp-call", json={"tool": "approval_action", "arguments": {"action": "deploy"}}
    ).json()
    result = first["response"]["result"]
    assert result["resultType"] == "input_required"
    retry = client.post(
        "/demo/mcp-call",
        json={
            "tool": "approval_action",
            "arguments": {"action": "deploy"},
            "input_responses": {"confirm": {"action": "accept", "content": {"approved": True}}},
            "request_state": result["requestState"],
        },
    ).json()
    assert "executed: deploy" in retry["response"]["result"]["content"][0]["text"]


def test_compose_and_workflow_yaml_are_valid() -> None:
    yaml = pytest.importorskip("yaml")

    root = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
    assert set(root["services"]) == {
        "agent-serve",
        "demo-mcp-server",
        "mock-worker-1",
        "mock-worker-2",
        "mock-worker-3",
    }
    agent_env = root["services"]["agent-serve"]["environment"]
    assert "demo-mcp-server" in agent_env["MCP_SERVER_URL"]
    assert "mock-worker-1" in agent_env["WORKER_ENDPOINTS"]
    # MCP server publishes no host port (internal network only)
    assert "ports" not in root["services"]["demo-mcp-server"]

    stack = yaml.safe_load(
        (REPO / "examples" / "full_stack_integration" / "docker-compose.stack.yml").read_text(
            encoding="utf-8"
        )
    )
    assert set(stack["services"]) >= {"llm-gateway", "agent-serve", "miniserve"}
    gateway_env = stack["services"]["llm-gateway"]["environment"]
    assert "agent-serve" in gateway_env["UPSTREAM_BASE_URL"]
    serve_env = stack["services"]["agent-serve"]["environment"]
    assert "miniserve" in serve_env["MINISERVE_BASE_URL"]

    for workflow in ("ci.yml", "release.yml"):
        parsed = yaml.safe_load(
            (REPO / ".github" / "workflows" / workflow).read_text(encoding="utf-8")
        )
        assert parsed["name"]


def test_dockerfile_is_non_root_with_healthcheck() -> None:
    dockerfile = (REPO / "Dockerfile").read_text(encoding="utf-8")
    assert "10001" in dockerfile
    assert "USER 10001:10001" in dockerfile
    assert "HEALTHCHECK" in dockerfile


def test_readme_local_links_exist() -> None:
    readme = (REPO / "README.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\(([^)]+)\)", readme)
    missing = []
    for link in links:
        target = link.split("#", 1)[0].strip()
        if not target or target.startswith(("http://", "https://", "mailto:")):
            continue
        if not (REPO / target).exists():
            missing.append(target)
    assert missing == []
