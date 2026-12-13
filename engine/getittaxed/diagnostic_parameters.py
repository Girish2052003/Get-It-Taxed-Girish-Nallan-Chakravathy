"""Whitelist effective numeric controls consulted by local change detectors."""
import math


class ObservedControls(dict):
    # Delegate lookups to the unmodified registry parameters. The built-in
    # adapters use get(key, default) for these bounds and numerical controls.
    # A model's private assets, device paths and unused options stay local.
    integers = frozenset({"max_items", "max_features", "warmup", "seed", "subsample", "n_trees"})
    decimals = frozenset({"alpha", "allowance", "minimum_scale"})

    def __init__(self, settings):
        super().__init__(settings)
        self.observed = {}

    def get(self, key, default=None):
        value = super().get(key, default)
        if key in self.integers or key in self.decimals:
            try:
                number = int(value) if key in self.integers else float(value)
                if math.isfinite(number):
                    self.observed[key] = number
            except (TypeError, ValueError, OverflowError):
                # The adapter still receives the original input and refuses
                # invalid controls. Never echo arbitrary data in an export.
                pass
        return value
