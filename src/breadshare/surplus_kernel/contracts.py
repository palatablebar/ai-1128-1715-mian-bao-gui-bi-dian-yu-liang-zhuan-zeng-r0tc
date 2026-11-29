from dataclasses import dataclass

from ..bread_features.contracts import ShelfTagFeatureVector, ShelfTagFeatureReference
from ..settings import SIGNALS


@dataclass(frozen=True, slots=True)
class SurplusEstimate:
    key: str
    value: float
    surplus_estimate_baseline: float
    feature_evidence: ShelfTagFeatureVector
    effects: tuple[tuple[str, float], ...]

    def display(self):
        return {
            'estimate': round(self.value, 4), 'baseline': round(self.surplus_estimate_baseline, 4),
            'effects': [{'signal': name, 'delta': round(value, 4)} for name, value in self.effects],
            **self.feature_evidence.evidence(),
        }


@dataclass(frozen=True, slots=True)
class SurplusEstimateFit:
    surplus_estimate_estimator: object
    shelf_tag_reference: ShelfTagFeatureReference
    pooled: float
    surplus_estimate_group_reference: dict[str, float]
    surplus_estimate_training_size: int

    def baseline_for(self, storefront_class):
        return self.surplus_estimate_group_reference.get(storefront_class, self.pooled)


def names(shelf_tags):
    return tuple(signal[0] for signal in SIGNALS)
