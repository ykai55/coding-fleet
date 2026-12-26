import copy
import os
import secrets
import threading
import time
from datetime import datetime, timezone

import docker
from docker.errors import APIError, DockerException, NotFound
from docker.types import LogConfig
from fastapi import HTTPException

from .storage import State

MIB = 1024 ** 2
GIB = 1024 ** 3
CONTAINER_PREFIX = "orca-user-"
NETWORK_PREFIX = "orca-net-"
VOLUME_PREFIX = "orca-home-"
HOME_DIR = "/home/orca"
DEFAULT_PIDS_LIMIT = 512
DEFAULT_SHM_SIZE = 512 * 1024 * 1024


class Controller:
    def __init__(self, settings, client=None):
        self.settings = settings
        self.state = State(settings)
        self.docker = client or docker.DockerClient(
            base_url=os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock"),
            version="1.45",
            timeout=settings.docker_timeout,
        )
        self.read_docker = client or docker.DockerClient(
            base_url=os.environ.get("DOCKER_HOST", "unix:///var/run/docker.sock"),
            version="1.45",
            timeout=5,
        )
        self.gateway_lock = threading.Lock()
        self.gateway_cache = None
        self.gateway_connections = {}
        self.closing = threading.Event()

    def close(self):
        self.closing.set()
        if self.read_docker is not self.docker:
            self.read_docker.close()
        self.docker.close()
        self.state.close()

    # ---- resource identity ----

    def labels(self, instance_id):
        return {
            "io.orca-fleet.project": "orca-fleet",
            "io.orca-fleet.controller": self.state.data["owner"],
            "io.orca-fleet.instance": instance_id,
        }

    def owned(self, obj, instance_id):
        labels = obj.attrs.get("Labels") or obj.attrs.get("Config", {}).get("Labels") or {}
        if any(labels.get(k) != v for k, v in self.labels(instance_id).items()):
            raise HTTPException(409, "Resource name occupied by a foreign Docker resource; manual reconciliation required")
        return obj

    def get_resource(self, collection, name, instance_id):
        try:
            return self.owned(collection.get(name), instance_id)
        except NotFound:
            return None

    def container_name(self, instance_id):
        return CONTAINER_PREFIX + instance_id

    def network_name(self, instance_id):
        return NETWORK_PREFIX + instance_id

    def volume_name(self, instance_id):
        return VOLUME_PREFIX + instance_id

    def container(self, instance_id):
        return self.get_resource(self.docker.containers, self.container_name(instance_id), instance_id)

    def network(self, instance_id):
        return self.get_resource(self.docker.networks, self.network_name(instance_id), instance_id)

    def volume(self, instance_id):
        return self.get_resource(self.docker.volumes, self.volume_name(instance_id), instance_id)

    # ---- state ----

    def load(self, instance_id, include_deleted=False):
        with self.state.lock:
            record = self.state.data["instances"].get(instance_id)
            if record is None or (record.get("deleted") and not include_deleted):
                raise HTTPException(404, "Instance not found")
            return copy.deepcopy(record)

    def save(self, record):
        with self.state.lock:
            self.state.data["instances"][record["id"]] = copy.deepcopy(record)
            self.state.save()

    # ---- readiness ----

    def system(self):
        errors = []
        quota_mode = "development"
        quota_enforced = False
        try:
            self.docker.ping()
            self.docker.images.get(self.settings.image)
            self.docker.containers.get(self.settings.gateway_container)
        except Exception:
            errors.append("Docker, configured runtime image or gateway container unavailable; build the runtime image and start the stack first")
        return {
            "quota_mode": quota_mode,
            "quota_enforced": quota_enforced,
            "ready": not errors,
            "errors": errors,
            "image": self.settings.image,
            "data_root": str(self.settings.data_root),
        }

    def preflight(self):
        result = self.system()
        if not result["ready"]:
            raise HTTPException(503, "; ".join(result["errors"]))

    # ---- docker resources ----

    def ensure_network(self, instance_id):
        network = self.network(instance_id)
        if network is not None:
            return network
        try:
            return self.docker.networks.create(self.network_name(instance_id), driver="bridge", labels=self.labels(instance_id))
        except APIError:
            # A concurrent request may have created it with the same ownership labels.
            network = self.network(instance_id)
            if network is not None:
                return network
            raise

    def ensure_volume(self, instance_id):
        volume = self.volume(instance_id)
        if volume is not None:
            return volume
        try:
            return self.docker.volumes.create(name=self.volume_name(instance_id), driver="local", labels=self.labels(instance_id))
        except APIError:
            volume = self.volume(instance_id)
            if volume is not None:
                return volume
            raise

    def gateway(self, force=False):
        with self.gateway_lock:
            cached = self.gateway_cache
            if force or not cached or time.monotonic() >= cached[0]:
                gateway = self.docker.containers.get(self.settings.gateway_container)
                self.gateway_cache = (time.monotonic() + 5, gateway)
                return gateway
            return cached[1]

    def reconcile_gateway(self, instance_id, network=None, force=False):
        gateway = self.gateway(force=force)
        connected = self.gateway_connections.get(instance_id)
        if network is None and connected and connected[0] == gateway.id and time.monotonic() < connected[1]:
            return
        network = network or self.network(instance_id)
        if network is None:
            raise HTTPException(503, "Managed instance network missing; rebuild the instance")
        self.owned(network, instance_id)
        network.reload()
        if gateway.id not in network.attrs.get("Containers", {}):
            try:
                network.connect(gateway)
                network.reload()
            except APIError:
                network.reload()
                if gateway.id not in network.attrs.get("Containers", {}):
                    raise
        self.gateway_connections[instance_id] = (gateway.id, time.monotonic() + 5)

    def container_env(self, record):
        pairing = record["pairing_address"].rstrip("/")
        if pairing.startswith("https://"):
            pair_ws = "wss://" + pairing[len("https://"):]
        else:
            pair_ws = "ws://" + pairing[len("http://"):]
        env = {
            "HOME": HOME_DIR,
            "USER": "orca",
            "LOGNAME": "orca",
            "SHELL": "/bin/bash",
            "PATH": "/home/orca/.local/bin:/opt/antigravity/bin:/opt/opencode/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "LANG": "C.UTF-8",
            "ORCA_USER_DATA_PATH": "/home/orca/.orca",
            "ORCA_PAIRING_ADDRESS": pairing,
            "ORCA_PAIR_ADDRESS": pair_ws,
            "ORCA_PAIR_TOKEN": record["pair_token"],
        }
        for key, value in record.get("env", {}).items():
            env[key] = value
        return [f"{key}={value}" for key, value in sorted(env.items())]

    def create_container(self, record):
        instance_id = record["id"]
        network = self.ensure_network(instance_id)
        volume = self.ensure_volume(instance_id)
        mem = int(record["memory_mb"]) * MIB
        kwargs = dict(
            image=self.settings.image,
            name=self.container_name(instance_id),
            hostname=self.container_name(instance_id),
            user="1000:1000",
            working_dir=HOME_DIR,
            environment=self.container_env(record),
            volumes={volume.name: {"bind": HOME_DIR, "mode": "rw"}},
            network=network.name,
            labels=self.labels(instance_id),
            nano_cpus=int(round(float(record["cpu"]) * 1_000_000_000)),
            mem_limit=mem,
            memswap_limit=mem,
            pids_limit=DEFAULT_PIDS_LIMIT,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true", "seccomp=unconfined"],
            read_only=True,
            init=True,
            tmpfs={
                "/tmp": "rw,nosuid,nodev,size=512m,mode=1777",
                "/run": "rw,nosuid,nodev,size=64m,mode=1777",
                "/var/tmp": "rw,nosuid,nodev,size=64m,mode=1777",
            },
            shm_size=DEFAULT_SHM_SIZE,
            restart_policy={"Name": "unless-stopped"},
        )
        try:
            kwargs["log_config"] = LogConfig(type="local", config={"max-size": "10m", "max-file": "3"})
        except Exception:
            pass
        try:
            return self.docker.containers.create(**kwargs)
        except APIError:
            # Clean up a freshly-created network only when this request created it and no container exists.
            if self.container(instance_id) is None:
                try:
                    network.reload()
                    if not network.attrs.get("Containers"):
                        network.remove()
                except Exception:
                    pass
            raise

    def ensure_container(self, record):
        instance_id = record["id"]
        container = self.container(instance_id)
        if container is not None:
            return container
        return self.create_container(record)

    def update_resources(self, container, record):
        mem = int(record["memory_mb"]) * MIB
        values = {
            "nano_cpus": int(round(float(record["cpu"]) * 1_000_000_000)),
            "mem_limit": mem,
            "memswap_limit": mem,
        }
        try:
            container.update(pids_limit=DEFAULT_PIDS_LIMIT, **values)
        except TypeError:
            container.update(**values)
        except APIError:
            # Older daemons may reject pids_limit on update; apply the core limits at least.
            container.update(**values)

    # ---- public/private records ----

    def record(self, instance_id):
        with self.state.instance_lock(instance_id):
            record = self.load(instance_id)
            container = self.container(instance_id)
            status = "missing" if container is None else ("running" if container.status == "running" else "stopped")
            error = record.get("error")
            if container is not None:
                state = container.attrs.get("State", {})
                exit_code = state.get("ExitCode", 0)
                stopped_run = {
                    "id": container.id,
                    "started_at": state.get("StartedAt"),
                    "finished_at": state.get("FinishedAt"),
                }
                intentionally_stopped = container.status == "exited" and record.get("stopped_run") == stopped_run
                if state.get("OOMKilled") and container.status != "running" and not intentionally_stopped:
                    error = error or "Runtime exceeded its memory limit; increase memory or reduce workload, then restart"
                elif (
                    not intentionally_stopped
                    and container.status in {"exited", "dead", "restarting"}
                    and isinstance(exit_code, int)
                    and exit_code not in {0, 143}
                ):
                    error = error or f"Runtime exited with code {exit_code}; check personal data and resources, then restart or rebuild"
                elif container.status == "running" and state.get("Health", {}).get("Status") == "unhealthy":
                    error = error or "Runtime health check failed; check configuration and available resources, then restart or rebuild"
                if container.status == "running":
                    try:
                        self.reconcile_gateway(instance_id)
                    except HTTPException as exc:
                        if exc.status_code == 409:
                            raise
                        error = error or "Gateway network unavailable; automatic reconciliation will retry"
                    except (DockerException, OSError):
                        error = error or "Gateway network unavailable; automatic reconciliation will retry"
            result = {key: record.get(key) for key in ("id", "cpu", "memory_mb", "disk_gb", "env", "pairing_address", "pair_token")}
            result.update(
                status="error" if error else status,
                backend_url=f"http://{self.container_name(instance_id)}:{self.settings.backend_port}",
                pair_url=f"http://{self.container_name(instance_id)}:{self.settings.pair_port}",
                image=container.attrs.get("Config", {}).get("Image", self.settings.image) if container else self.settings.image,
            )
            if error:
                result["error"] = error
            return result

    def put(self, instance_id, spec):
        self.preflight()
        with self.state.instance_lock(instance_id):
            existing = None
            try:
                existing = self.load(instance_id, include_deleted=True)
            except HTTPException:
                existing = None
            if existing is None:
                env = spec.env if spec.env is not None else {}
                alive = True
                record = {
                    "id": instance_id,
                    "cpu": float(spec.cpu),
                    "memory_mb": int(spec.memory_mb),
                    "disk_gb": int(spec.disk_gb),
                    "env": dict(env),
                    "pairing_address": spec.pairing_address,
                    "pair_token": secrets.token_hex(32),
                }
            else:
                env = existing.get("env", {}) if spec.env is None else dict(spec.env)
                alive = not existing.get("deleted")
                record = {
                    **existing,
                    "cpu": float(spec.cpu),
                    "memory_mb": int(spec.memory_mb),
                    "disk_gb": int(spec.disk_gb),
                    "env": dict(env),
                    "pairing_address": spec.pairing_address,
                    "deleted": False,
                }
                if not record.get("pair_token"):
                    record["pair_token"] = secrets.token_hex(32)
            self.save(record)
            container = self.ensure_container(record)
            if container.status == "running":
                try:
                    self.update_resources(container, record)
                except APIError as exc:
                    raise HTTPException(503, "Instance is running and resource limits could not be updated; rebuild instead") from exc
            elif existing is not None:
                self.update_resources(container, record)
            return self.record(instance_id)

    def action(self, instance_id, action):
        with self.state.instance_lock(instance_id):
            record = self.load(instance_id)
            if action == "start":
                container = self.ensure_container(record)
                self.ensure_network(instance_id)
                self.reconcile_gateway(instance_id, force=True)
                if container.status != "running":
                    container.start()
                    record["stopped_run"] = None
                    self.save(record)
                return self.record(instance_id)
            if action == "stop":
                container = self.container(instance_id)
                if container is not None and container.status == "running":
                    container.stop(timeout=10)
                    container.reload()
                    state = container.attrs.get("State", {})
                    record["stopped_run"] = {
                        "id": container.id,
                        "started_at": state.get("StartedAt"),
                        "finished_at": state.get("FinishedAt"),
                    }
                    self.save(record)
                return self.record(instance_id)
            if action == "restart":
                container = self.ensure_container(record)
                self.ensure_network(instance_id)
                self.reconcile_gateway(instance_id, force=True)
                if container.status == "running":
                    container.stop(timeout=10)
                container.start()
                record["stopped_run"] = None
                self.save(record)
                return self.record(instance_id)
            if action == "rebuild":
                self.preflight()
                container = self.container(instance_id)
                if container is not None:
                    container.remove(force=True)
                self.gateway_connections.pop(instance_id, None)
                new_container = self.create_container(record)
                self.ensure_network(instance_id)
                self.reconcile_gateway(instance_id, force=True)
                new_container.start()
                record["stopped_run"] = None
                self.save(record)
                return self.record(instance_id)
            raise HTTPException(400, "Unknown lifecycle action")

    def delete(self, instance_id):
        with self.state.instance_lock(instance_id):
            record = self.load(instance_id, include_deleted=True)
            container = self.container(instance_id)
            if container is not None:
                container.remove(force=True)
            network = self.network(instance_id)
            if network is not None:
                try:
                    network.remove()
                except APIError:
                    pass
            self.gateway_connections.pop(instance_id, None)
            record["deleted"] = True
            record["stopped_run"] = None
            self.save(record)
            return {"id": instance_id, "deleted": True}

    def stats(self, instance_id):
        with self.state.instance_lock(instance_id):
            self.load(instance_id)
            container = self.container(instance_id)
            if container is None:
                return {
                    "status": "missing",
                    "cpu_percent": None,
                    "memory_bytes": None,
                    "memory_limit_bytes": None,
                    "disk_used_bytes": None,
                    "disk_limit_bytes": None,
                    "disk_enforced": False,
                }
            record = self.load(instance_id)
            status = "running" if container.status == "running" else "stopped"
            cpu_percent = None
            memory_bytes = None
            memory_limit = int(record["memory_mb"]) * MIB
            if status == "running":
                try:
                    data = container.stats(stream=False)
                    cpu = data.get("cpu_stats", {})
                    previous = data.get("precpu_stats", {})
                    cpu_total = cpu.get("cpu_usage", {}).get("total_usage")
                    previous_total = previous.get("cpu_usage", {}).get("total_usage")
                    system = cpu.get("system_cpu_usage")
                    previous_system = previous.get("system_cpu_usage")
                    online = cpu.get("online_cpus") or len(cpu.get("cpu_usage", {}).get("percpu_usage") or []) or 1
                    if None not in (cpu_total, previous_total, system, previous_system) and system > previous_system:
                        delta = max(cpu_total - previous_total, 0)
                        cpu_percent = delta / (system - previous_system) * online * 100
                    mem = data.get("memory_stats", {})
                    usage = mem.get("usage")
                    if isinstance(usage, (int, float)):
                        cache = (mem.get("stats") or {}).get("cache", 0) or 0
                        memory_bytes = max(0, usage - cache) if isinstance(cache, (int, float)) else max(0, usage)
                    if isinstance(mem.get("limit"), (int, float)):
                        memory_limit = int(mem["limit"])
                except (DockerException, APIError, KeyError, TypeError, ValueError):
                    pass
            return {
                "status": status,
                "cpu_percent": cpu_percent,
                "memory_bytes": memory_bytes,
                "memory_limit_bytes": memory_limit,
                "disk_used_bytes": None,
                "disk_limit_bytes": int(record["disk_gb"]) * GIB,
                "disk_enforced": False,
            }

    def reconcile_all(self):
        try:
            records = list(self.state.data.get("instances", {}).items())
        except Exception:
            return
        for instance_id, rec in records:
            if self.closing.is_set() or rec.get("deleted"):
                continue
            try:
                container = self.container(instance_id)
                if container is None:
                    continue
                if container.status == "running":
                    self.reconcile_gateway(instance_id)
                try:
                    policy = container.attrs.get("HostConfig", {}).get("RestartPolicy", {}).get("Name")
                    if policy != "unless-stopped":
                        container.update(restart_policy={"Name": "unless-stopped"})
                except (DockerException, APIError, TypeError):
                    pass
            except Exception:
                continue
