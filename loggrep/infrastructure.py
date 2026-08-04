from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from sam.models.microservice import Microservice, parse_microservices
from sam.models.topology import (
    cluster_by_id,
    legacy_ssh_endpoint,
    parse_clusters,
    parse_servers,
    server_by_id,
)
from sam.services.ssh_client import SshEndpoint


@dataclass(frozen=True)
class HostTarget:
    host_id: str
    endpoint: SshEndpoint
    label: str


def load_infrastructure(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Infrastructure не найден: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"Infrastructure должен быть mapping YAML: {path}")
    return raw


def resolve_infrastructure_path(config_path: Path, spec: str | None) -> Path | None:
    if not spec:
        return None
    p = Path(spec).expanduser()
    if not p.is_absolute():
        p = (config_path.parent / p).resolve()
    return p


def list_microservices(infra: dict[str, Any]) -> list[Microservice]:
    return parse_microservices(infra)


def find_microservice(infra: dict[str, Any], query: str) -> Microservice:
    q = query.strip().lower()
    matches: list[Microservice] = []
    for svc in parse_microservices(infra):
        if svc.id.lower() == q or svc.display_name.lower() == q:
            matches.append(svc)
        elif q in svc.id.lower() or q in svc.display_name.lower():
            matches.append(svc)
    if not matches:
        raise ValueError(f"Микросервис не найден: {query!r}")
    if len(matches) > 1:
        exact = [s for s in matches if s.id.lower() == q or s.display_name.lower() == q]
        if len(exact) == 1:
            return exact[0]
        names = ", ".join(f"{s.id} ({s.display_name})" for s in matches)
        raise ValueError(f"Неоднозначный микросервис {query!r}: {names}")
    return matches[0]


def _endpoint_from_host(host: Any, *, timeout_sec: float) -> SshEndpoint:
    return SshEndpoint(
        host=host.host,
        port=host.port,
        username=host.username,
        password=host.password,
        key_filename=host.key_filename,
        timeout_sec=timeout_sec,
    )


def hosts_for_microservice(
    infra: dict[str, Any],
    svc: Microservice,
    *,
    host_filter: tuple[str, ...] = (),
    ssh_timeout_sec: float = 30.0,
) -> list[HostTarget]:
    """Все узлы, с которых качать логи микросервиса."""
    targets: list[HostTarget] = []

    if svc.target_type == "cluster":
        cluster = cluster_by_id(infra, svc.target_id)
        if cluster is None:
            raise ValueError(f"Кластер «{svc.target_id}» не найден для {svc.id}")
        hosts = list(cluster.hosts)
        if host_filter:
            allowed = {h.lower() for h in host_filter}
            hosts = [h for h in hosts if h.id.lower() in allowed]
            if not hosts:
                raise ValueError(
                    f"Ни один host из {host_filter} не найден в кластере {svc.target_id}"
                )
        for h in hosts:
            if not h.host or not h.username:
                raise ValueError(f"Заполните host/username для узла {h.id}")
            targets.append(
                HostTarget(
                    host_id=h.id,
                    endpoint=_endpoint_from_host(h, timeout_sec=ssh_timeout_sec),
                    label=f"{cluster.display_name}/{h.id}",
                )
            )
        return targets

    if svc.target_type == "server":
        srv = server_by_id(infra, svc.target_id)
        if srv is None:
            raise ValueError(f"Сервер «{svc.target_id}» не найден для {svc.id}")
        if host_filter and srv.id.lower() not in {h.lower() for h in host_filter}:
            raise ValueError(f"host_filter {host_filter} не совпадает с server {srv.id}")
        if not srv.host or not srv.username:
            raise ValueError(f"Заполните host/username для сервера {srv.id}")
        return [
            HostTarget(
                host_id=srv.id,
                endpoint=SshEndpoint(
                    host=srv.host,
                    port=srv.port,
                    username=srv.username,
                    password=srv.password,
                    key_filename=srv.key_filename,
                    timeout_sec=ssh_timeout_sec,
                ),
                label=srv.display_name,
            )
        ]

    legacy = legacy_ssh_endpoint(infra, timeout_sec=ssh_timeout_sec)
    if legacy:
        return [
            HostTarget(
                host_id="default",
                endpoint=legacy,
                label=legacy.host,
            )
        ]

    raise ValueError(
        f"Микросервис {svc.id}: неизвестный target_type={svc.target_type!r}"
    )


def list_hosts_for_service(infra: dict[str, Any], svc: Microservice) -> list[str]:
    return [t.host_id for t in hosts_for_microservice(infra, svc)]
