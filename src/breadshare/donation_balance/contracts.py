from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Readout:
    donation_round_selected: int
    exposed: int
    missed: int
    held_exposure: int
    value: float
    per_group: dict

    def json(self):
        return {'selected': self.donation_round_selected, 'exposed': self.exposed, 'missed': self.missed,
                'held_exposure': self.held_exposure, 'value': self.value, 'cohorts': self.per_group}


@dataclass(frozen=True, slots=True)
class Comparison:
    surplus_estimate_model: Readout
    surplus_estimate_baseline: Readout
    lost: tuple[str, ...]
    gained: tuple[str, ...]

    def json(self):
        return {'model': self.surplus_estimate_model.json(), 'baseline': self.surplus_estimate_baseline.json(), 'lost': self.lost,
                'gained': self.gained, 'delta': round(self.surplus_estimate_model.value - self.surplus_estimate_baseline.value, 4)}
