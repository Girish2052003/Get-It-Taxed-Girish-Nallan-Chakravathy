"""Executable, extensible capability registry. It never installs packages."""
from __future__ import annotations

import copy
import re
from .contracts import Algorithm
from .acceleration import POLICY_DEFAULTS, RESOURCE_POLICY_KEYS


def device_policy(parameters, config):
    # Current persisted/run policy is authoritative over learned parameters.
    # Missing legacy fields retain their adapter defaults, never model values.
    for key in RESOURCE_POLICY_KEYS:
        if key in config:
            parameters[key] = config[key]
        else:
            parameters.pop(key, None)
    parameters.update({key: config.get(key, default) for key, default in POLICY_DEFAULTS.items()})


class AlgorithmRegistry:
    def __init__(self, algorithms=None, *, dependency_paths=None, dependency_candidates=None):
        if algorithms is None:
            from .algorithms import get_algorithms
            algorithms = get_algorithms()
        self._algorithms = {}
        self.dependency_paths = dependency_paths or (lambda: [])
        self.dependency_candidates = dependency_candidates or self.dependency_paths
        for algorithm in algorithms:
            self.register(algorithm)

    def register(self, algorithm):
        if not isinstance(algorithm, Algorithm) or type(algorithm).run is Algorithm.run:
            raise ValueError("A registered algorithm must have an executable implementation.")
        spec = algorithm.spec
        if not re.fullmatch(r"[a-z][a-z0-9_.-]{1,95}", spec.id) or not spec.capabilities:
            raise ValueError("An algorithm needs a stable identifier and capabilities.")
        if spec.id in self._algorithms:
            raise ValueError("Duplicate algorithm identifier: " + spec.id)
        if type(spec.implementation_version) is not int or spec.implementation_version < 1:
            raise ValueError("An algorithm needs a positive implementation version.")
        if spec.supervised and type(algorithm).fit is Algorithm.fit:
            raise ValueError("A learning algorithm must implement fitting.")
        self._algorithms[spec.id] = algorithm

    def specifications(self):
        """Declared metadata without evaluating dependencies or opening models."""
        return [adapter.spec.public() for adapter in self._algorithms.values()]

    def get(self, identity):
        if identity not in self._algorithms:
            raise ValueError("Unknown installed learning algorithm: " + str(identity))
        return self._algorithms[identity]

    def parameters(self, identity, config, *, dependency_paths=None):
        params = copy.deepcopy(config)
        params.update({key: value for key, value in config.get("algorithm_parameters", {}).get(identity, {}).items()
                       if key != "parameter_candidates"})
        params["local_asset"] = copy.deepcopy(config.get("local_assets", {}).get(identity))
        params["_dependency_paths"] = list(self.dependency_paths() if dependency_paths is None else dependency_paths)
        # Device authority is operational policy, never a strategy/model hint.
        device_policy(params, config)
        # Only the trusted bounded asset-evaluation path can set this flag
        # after constructing ordinary registry parameters.
        params.pop("_asset_qualification", None)
        return params

    def execution_parameters(self, identity, config, model_parameters=None, *, dependency_paths=None):
        params = (copy.deepcopy(model_parameters) if model_parameters is not None else
                  self.parameters(identity, config, dependency_paths=dependency_paths))
        # A learned coefficient/asset remains reproducible; an older model does
        # not have permission to exceed today's request/run resource limits.
        for key in ("resource_adaptation", "max_memory_mb", "memory_reserve_mb", "max_items", "worker_startup_timeout_ms"):
            if key in config:
                params[key] = config[key]
        device_policy(params, config)
        params.pop("_asset_qualification", None)
        return params

    def catalogue(self, config, capability=None, *, dependency_paths=None):
        result = []
        dependency_paths = self.dependency_paths() if dependency_paths is None else dependency_paths
        for adapter in self._algorithms.values():
            spec = adapter.spec
            if capability and capability not in spec.capabilities:
                continue
            try:
                availability = adapter.availability(self.parameters(spec.id, config, dependency_paths=dependency_paths))
                if not isinstance(availability, dict) or type(availability.get("available")) is not bool:
                    raise ValueError("Adapter did not report availability.")
            except Exception as exc:
                availability = {"available": False, "reason": str(exc)[:500]}
            if spec.id in config.get("disabled_algorithms", []):
                availability = {"available": False, "reason": "Disabled in the saved learning settings."}
            result.append({**spec.public(), **availability})
        return result

    def candidates(self, config, capability):
        return [self.get(item["id"]) for item in self.catalogue(config, capability) if item["available"]]
