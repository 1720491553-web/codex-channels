"""Opt-in, backed-up Codex configuration transactions with scoped rollback."""
from __future__ import annotations
import copy
import hashlib
import os
from pathlib import Path
import time
import tomlkit
from .storage import Lease, atomic

PROVIDER = "codex_suite"
FIELDS = ("model_provider", "model", "model_reasoning_effort", "model_catalog_json")


def codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


class ConfigManager:
    def __init__(self, store, home=None):
        self.store = store
        self.home = Path(home or codex_home())
        self.path = self.home / "config.toml"

    def read(self):
        raw = self.path.read_bytes() if self.path.exists() else b""
        return raw, tomlkit.parse(raw.decode("utf-8-sig"))

    def apply(self, port, token, model, effort):
        if not model or "__via__" not in model:
            raise ValueError("请先选择一个具体的模型与渠道")
        lease = Lease(self.store.root, "config")
        try:
            raw, cfg = self.read()
            original = cfg.unwrap()
            manifest = self.store.get("config_transaction")
            owned = cfg.get("model_providers", {}).get(PROVIDER)
            if manifest and manifest["path"] != str(self.path.resolve()):
                raise RuntimeError("另一个 Codex 配置仍由程序管理，请先回退它")
            if owned is not None and (not manifest or dict(owned) != manifest["provider"]):
                raise RuntimeError("同名提供商已被其他配置占用或修改，请先核对")
            fields = dict(model_provider=PROVIDER, model=model, model_reasoning_effort=effort,
                          model_catalog_json=str((self.store.root / "models.json").resolve()))
            provider = dict(name="Codex 渠道管理", base_url=f"http://127.0.0.1:{port}/v1",
                            model_catalog_url=f"http://127.0.0.1:{port}/v1/models", wire_api="responses",
                            experimental_bearer_token=token, supports_websockets=False,
                            request_max_retries=0, stream_max_retries=0, stream_idle_timeout_ms=3600000)
            if manifest:
                for key, value in manifest["fields"].items():
                    if original.get(key) != value:
                        raise RuntimeError("Codex 的模型设置已被外部修改，请先回退原配置事务后再应用")
            backup = self.store.root / "backups" / (f"config-{time.time_ns()}.toml")
            atomic(backup, raw)
            previous = manifest["previous"] if manifest else {k: {"present": k in original, "value": original.get(k)} for k in FIELDS}
            for key, value in fields.items():
                cfg[key] = value
            if "model_providers" not in cfg:
                cfg["model_providers"] = tomlkit.table()
            cfg["model_providers"][PROVIDER] = provider
            data = tomlkit.dumps(cfg).encode()
            if self.path.exists() and self.path.read_bytes() != raw:
                raise RuntimeError("config.toml 已变化，请重试")
            transaction = dict(path=str(self.path.resolve()), previous=previous, fields=fields, provider=provider, backup=str(backup))
            self.store.set("config_transaction", transaction)
            try:
                atomic(self.path, data)
            except BaseException:
                self.store.set("config_transaction", manifest)
                raise
            return backup
        finally:
            lease.close()

    def rollback(self):
        lease = Lease(self.store.root, "config")
        try:
            manifest = self.store.get("config_transaction")
            if not manifest:
                return False
            if manifest["path"] != str(self.path.resolve()):
                raise RuntimeError("配置路径不匹配，未修改文件")
            raw, cfg = self.read()
            owned = cfg.get("model_providers", {}).get(PROVIDER)
            if owned is not None and dict(owned) != manifest["provider"]:
                raise RuntimeError("程序管理的提供商已被外部修改，请核对后回退")
            if owned is not None:
                del cfg["model_providers"][PROVIDER]
            for key, value in manifest["fields"].items():
                if cfg.get(key) == value:
                    old = manifest["previous"][key]
                    if old["present"]:
                        cfg[key] = old["value"]
                    else:
                        cfg.pop(key, None)
            atomic(self.store.root / "backups" / f"rollback-{time.time_ns()}.toml", raw)
            if self.path.read_bytes() != raw:
                raise RuntimeError("config.toml 已变化，请重试")
            atomic(self.path, tomlkit.dumps(cfg).encode())
            self.store.set("config_transaction", None)
            return True
        finally:
            lease.close()
