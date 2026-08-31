from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_grafana_dashboard_and_provisioning_are_valid() -> None:
    dashboard = json.loads(
        (ROOT / "deploy/grafana/dashboards/inferpilot.json").read_text(encoding="utf-8")
    )
    datasource = yaml.safe_load(
        (ROOT / "deploy/grafana/provisioning/datasources/inferpilot.yml").read_text(encoding="utf-8")
    )
    provider = yaml.safe_load(
        (ROOT / "deploy/grafana/provisioning/dashboards/inferpilot.yml").read_text(encoding="utf-8")
    )

    assert dashboard["uid"] == "inferpilot-overview"
    assert len(dashboard["panels"]) >= 8
    expressions = " ".join(
        target["expr"]
        for panel in dashboard["panels"]
        for target in panel.get("targets", [])
    )
    assert "inferpilot_ttft_seconds_bucket" in expressions
    assert "inferpilot_gpu_utilization_ratio" in expressions
    assert datasource["datasources"][0]["url"] == "http://prometheus:9090"
    assert provider["providers"][0]["options"]["path"] == "/var/lib/grafana/dashboards"
