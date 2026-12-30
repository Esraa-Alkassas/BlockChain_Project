"""M2's public surface. Other members import from here only."""
from .addresses import normalize_recipient
from .features import baseline_flags, extract_features
from .model import FittedDetector, LogisticTrainer

__all__ = ["FittedDetector", "LogisticTrainer", "baseline_flags",
           "extract_features", "normalize_recipient"]
