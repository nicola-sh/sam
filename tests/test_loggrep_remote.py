from __future__ import annotations

from datetime import date
from pathlib import Path

import yaml

from loggrep.config import load_config
from loggrep.infrastructure import find_microservice, hosts_for_microservice, load_infrastructure
from loggrep.remote_fetch import fetch_host_day
from loggrep.remote_run import run_remote_job


def _sample_infra() -> dict:
    return {
        "clusters": [
            {
                "id": "fo",
                "name": "FO",
                "hosts": [
                    {
                        "id": "fo-01",
                        "host": "10.0.0.1",
                        "port": 22,
                        "username": "u1",
                    },
                    {
                        "id": "fo-02",
                        "host": "10.0.0.2",
                        "port": 22,
                        "username": "u2",
                    },
                ],
            }
        ],
        "microservices": [
            {
                "id": "switch-service",
                "name": "Switch Service",
                "target_type": "cluster",
                "target_id": "fo",
                "service_dir": "/srv/switch-service",
                "outputs": [
                    {"id": "main", "arch_prefix": "switch-service", "main_name": "switch-service"},
                ],
            }
        ],
    }


def test_load_remote_config_without_sources(tmp_path: Path):
    infra = tmp_path / "infra.yaml"
    infra.write_text(yaml.dump(_sample_infra()), encoding="utf-8")
    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text(
        yaml.dump({"infrastructure": str(infra), "scp": {"enabled": False}}),
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    assert cfg.sources == ()
    assert cfg.infrastructure_file == str(infra.resolve())


def test_find_microservice_and_hosts(tmp_path: Path):
    infra = _sample_infra()
    svc = find_microservice(infra, "switch")
    assert svc.id == "switch-service"
    targets = hosts_for_microservice(infra, svc)
    assert {t.host_id for t in targets} == {"fo-01", "fo-02"}

    filtered = hosts_for_microservice(infra, svc, host_filter=("fo-01",))
    assert len(filtered) == 1
    assert filtered[0].host_id == "fo-01"


def test_remote_fetch_host_mock(tmp_path: Path, monkeypatch):
    infra = _sample_infra()
    svc = find_microservice(infra, "switch-service")
    target = hosts_for_microservice(infra, svc, host_filter=("fo-01",))[0]

    log_data = b"2026-08-04 10:00:00 line1\n2026-08-04 10:01:00 line2\n"

    class FakeChannel:
        def recv_exit_status(self):
            return 0

    class FakeStdout:
        channel = FakeChannel()

        def read(self):
            return log_data

    class FakeClient:
        def exec_command(self, command, timeout=None):
            return None, FakeStdout(), FakeStdout()

        def close(self):
            pass

    monkeypatch.setattr("loggrep.remote_fetch.connect", lambda ep: FakeClient())
    monkeypatch.setattr(
        "loggrep.remote_fetch.stream_command",
        lambda client, cmd, timeout_sec=None: (0, log_data, b""),
    )

    files = fetch_host_day(
        svc,
        target,
        date(2026, 8, 4),
        tmp_path / "dl",
        remote_grep=None,
        command_timeout_sec=60,
    )
    assert len(files) == 1
    text = files[0].path.read_text(encoding="utf-8")
    assert "line1" in text
    assert "fo-01" in str(files[0].path)


def test_remote_job_with_filter_mock(tmp_path: Path, monkeypatch):
    infra_path = tmp_path / "infra.yaml"
    infra_path.write_text(yaml.dump(_sample_infra()), encoding="utf-8")
    cfg_path = tmp_path / "cfg.yaml"
    cfg_path.write_text(
        yaml.dump(
            {
                "infrastructure": str(infra_path),
                "remote": {"download_dir": str(tmp_path / "dl")},
                "filters": {"terminal": "41111111"},
                "scp": {"enabled": False},
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    infra = load_infrastructure(infra_path)

    raw = (
        b"41111111 2026-08-04 10:00:00 hit\n"
        b"99999999 2026-08-04 10:00:01 miss\n"
    )

    monkeypatch.setattr(
        "loggrep.remote_fetch.connect",
        lambda ep: type("C", (), {"exec_command": lambda *a, **k: None, "close": lambda s: None})(),
    )
    monkeypatch.setattr(
        "loggrep.remote_fetch.stream_command",
        lambda client, cmd, timeout_sec=None: (0, raw, b""),
    )

    result = run_remote_job(
        cfg,
        infra,
        "switch-service",
        "2026-08-04",
        full=True,
        do_scp=False,
        quiet=True,
    )
    assert result.ok
    assert result.files
    combined = "\n".join(f.path.read_text(encoding="utf-8") for f in result.files)
    assert "hit" in combined
    assert "miss" not in combined
