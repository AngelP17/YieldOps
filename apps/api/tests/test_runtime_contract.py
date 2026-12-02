"""Offline runtime contract tests; no deployed services or credentials required."""
import importlib
from dataclasses import asdict
from types import SimpleNamespace

import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.monte_carlo import MachineConfig, MonteCarloSimulator


def test_seeded_simulators_have_independent_random_streams():
    machines = [MachineConfig("M1", "machine", 100, .85, .05, .1, 2)]
    a = MonteCarloSimulator(42, use_rust=False)
    b = MonteCarloSimulator(42, use_rust=False)
    np.random.seed(99)
    expected = np.random.random()
    np.random.seed(99)
    result = a.run_simulation(machines, 3, 100)
    assert np.random.random() == expected
    assert asdict(result) == asdict(b.run_simulation(machines, 3, 100))
    assert result.p5 <= result.p50 <= result.p95 <= result.p99
    assert result.mean_throughput > 0
    assert np.isclose(sum(result.daily_throughputs), result.mean_throughput)
    assert result.bottleneck_analysis["top_bottleneck"] == "machine"
    down = [MachineConfig("M1", "machine", 100, .85, .05, 1, 2)]
    assert a.run_simulation(down, 3, 100).mean_throughput == 0


class FakeQuery:
    def __init__(self, table, failed):
        self.table, self.failed = table, failed

    def select(self, column, **kwargs):
        self.count = kwargs.get("count") == "exact"
        self.column = column
        return self

    def limit(self, _):
        return self

    def order(self, *_args, **_kwargs):
        return self

    def execute(self):
        if not self.count and self.table in self.failed:
            raise RuntimeError("internal details must not be exposed")
        count = int(self.table in {"transvec_shipments", "transvec_alerts", "geofences"})
        return SimpleNamespace(count=count, data=[{self.column: "2026-01-01T00:00:00Z"}] if count else [])


def test_integration_route_fails_closed_on_partial_probe(monkeypatch):
    import supabase
    failed = set()
    client = SimpleNamespace(table=lambda table: FakeQuery(table, failed))
    monkeypatch.setattr(supabase, "create_client", lambda *_args, **_kwargs: client)
    integration = importlib.import_module("app.api.v1.integration")
    monkeypatch.setattr(integration, "supabase_service", SimpleNamespace(client=client))
    monkeypatch.setattr(integration.settings, "SUPABASE_URL", "http://127.0.0.1:54321")
    monkeypatch.setattr(integration.settings, "SUPABASE_SERVICE_KEY", "offline-test-key")
    app = FastAPI()
    app.include_router(integration.router)
    with TestClient(app) as api:
        good = api.get("/transvec-pipeline-health")
        assert good.status_code == 200
        assert good.json()["overlay_pipeline_ready"] is True
        failed.add("transvec_alerts")
        bad = api.get("/transvec-pipeline-health").json()
        assert bad["overlay_pipeline_ready"] is False
        alert = next(c for c in bad["checks"] if c["table"] == "transvec_alerts")
        assert alert["reachable"] is False
        assert alert["error"] == "RuntimeError"
        failed.add("transvec_shipments")
        assert api.get("/transvec-pipeline-health").json()["overlay_pipeline_ready"] is False
