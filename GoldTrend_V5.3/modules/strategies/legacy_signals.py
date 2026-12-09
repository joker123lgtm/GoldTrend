"""Adapt the archived CoreSwing rule implementations to one target interface."""

import importlib.util
from pathlib import Path

import pandas as pd


def load_source(name, path: Path):
    module_spec = importlib.util.spec_from_file_location(name, path)
    if module_spec is None or module_spec.loader is None:
        raise ImportError(f"Cannot import archived strategy from {path}")
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    return module


class CoreSwing:
    def __init__(self, directory):
        self.sources = [directory / name for name in
                        ("coreswing_v1.py", "coreswing_v2.py", "coreswing_reentry.py")]
        self.v1, self.v2, self.reentry = [load_source(path.stem, path) for path in self.sources]

    def targets(self, bars):
        one = self.v1.build_targets(self.v1.indicators(bars))
        two = self.v2.build_regime_and_targets(self.v2.calculate_indicators(bars))
        signals = self.reentry.add_common_conditions(self.reentry.add_indicators(bars))
        reentry = {f"CORESWING_REENTRY_{name}": self.reentry.build_targets(signals, name).target_weight
                   for name in ("A", "B", "C")}
        return pd.DataFrame({"CORESWING_V1": one.target_weight, "CORESWING_V2": two.target_weight, **reentry})

