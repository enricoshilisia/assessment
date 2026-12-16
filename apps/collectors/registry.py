"""Collector registry. BUILD_PLAN §7.

Collectors are plugins registered by decorator. The registry is what lets the
runner ask "everything that can answer canonical control SOV-004" without any
module importing another collector.
"""

from __future__ import annotations

import importlib
import logging
import pkgutil

from .base import BaseCollector

logger = logging.getLogger(__name__)

_REGISTRY: dict[str, type[BaseCollector]] = {}


def register_collector(cls: type[BaseCollector]) -> type[BaseCollector]:
    if not issubclass(cls, BaseCollector):
        raise TypeError(f"{cls.__name__} is not a BaseCollector.")
    # Enforced here rather than on subclass creation, so intermediate bases such
    # as GraphCollector and AzureCollector can exist without a key.
    if not getattr(cls, "key", None):
        raise TypeError(f"{cls.__name__} must define a `key` to be registered.")
    if not getattr(cls, "service", None):
        raise TypeError(f"{cls.__name__} must define a `service` to be registered.")
    if cls.key in _REGISTRY and _REGISTRY[cls.key] is not cls:
        raise ValueError(
            f"Duplicate collector key {cls.key!r}: "
            f"{_REGISTRY[cls.key].__name__} and {cls.__name__}."
        )
    _REGISTRY[cls.key] = cls
    return cls


def get_collector(key: str) -> BaseCollector:
    autodiscover()
    try:
        return _REGISTRY[key]()
    except KeyError:
        raise KeyError(f"No collector registered under {key!r}.") from None


def all_collectors() -> list[BaseCollector]:
    autodiscover()
    return [cls() for cls in _REGISTRY.values()]


def collectors_for_service(service: str) -> list[BaseCollector]:
    return [c for c in all_collectors() if c.service == service]


def collectors_for_tier(tier: str) -> list[BaseCollector]:
    return [c for c in all_collectors() if c.auth_tier == tier]


def collectors_answering(canonical_code: str) -> list[BaseCollector]:
    return [c for c in all_collectors() if canonical_code in c.answers]


def registered_keys() -> list[str]:
    autodiscover()
    return sorted(_REGISTRY)


def services() -> list[str]:
    """Distinct services, used by the runner to batch work."""
    return sorted({c.service for c in all_collectors()})


_discovered = False


def autodiscover() -> None:
    """Import every collector module so the decorators run.

    Idempotent — the runner, the health check and the admin all call it.
    """
    global _discovered
    if _discovered:
        return
    _discovered = True

    from . import azure, microsoft, powershell  # noqa: F401

    for package in (microsoft, azure, powershell):
        for module_info in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
            try:
                importlib.import_module(module_info.name)
            except Exception:
                # A broken collector module must not take down the whole
                # registry — the rest of the suite still has work to do.
                logger.exception("Could not import collector module %s", module_info.name)
