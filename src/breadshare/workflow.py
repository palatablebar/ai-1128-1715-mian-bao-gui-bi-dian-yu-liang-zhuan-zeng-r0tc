from dataclasses import asdict
from functools import lru_cache
from pathlib import Path

from .shelf_tags.service import load_shelf_tag_packet
from .closeout_clock.contracts import PickupAmendmentWindow
from .closeout_clock.service import trace_pickup_amendment, reconstruct_shelf_tag_history
from .bread_features.service import describe_surplus_estimate_inputs, explain_indicators
from .surplus_kernel.service import fit, estimate_shelf_tag
from .charity_replay.service import replay_donation_round, review_surplus_estimate
from .pickup_rounds.contracts import DonationRoundCapacity
from .pickup_rounds.service import prepare_donation_round, propose_donation_round_line
from .donation_balance.service import compare, districts, donation_round_physical_readout, balance_donation_round
from .bakery_registry.export import digest
from .settings import AREA_LIMIT, CHANNELS, CHANNEL_LIMITS, DEFAULT_BUDGET, SIGNALS, TARGET_NAME
from .settings import EVALUATION_END, FREEZE, VALIDATION_START, EMBARGO_HOURS, MODEL_LABEL, CAPACITY_LABEL

ROOT = Path(__file__).resolve().parents[2]


class DonationRoundDesk:
    def __init__(self, records=ROOT / 'sample_data', pickup_amendment_window=None, voided_readings=()):
        self.records = records
        self.pickup_amendment_window = pickup_amendment_window or PickupAmendmentWindow(VALIDATION_START, EVALUATION_END, FREEZE, EMBARGO_HOURS)
        self.shelf_tag_intake, closeout_tallys, self.closeout_tally_rejections = load_shelf_tag_packet(records)
        self.voided_readings = tuple(voided_readings)
        self.shelf_tag_population = reconstruct_shelf_tag_history(self.shelf_tag_intake.records, closeout_tallys, self.pickup_amendment_window, self.voided_readings)
        self.surplus_estimate_model = fit(self.shelf_tag_population.surplus_estimate_training)
        self.handoff_check_report = replay_donation_round(self.surplus_estimate_model, self.shelf_tag_population.handoff_check_holdout)
        self.active_shelf_tags = {row.key: row for row in self.shelf_tag_population.active_shelf_tags}
        self.surplus_estimates = {key: estimate_shelf_tag(self.surplus_estimate_model, shelf_tag, attribution=True) for key, shelf_tag in self.active_shelf_tags.items()}
        self.forecasts = {key: review_surplus_estimate(self.active_shelf_tags[key], surplus_estimate, self.handoff_check_report)
                          for key, surplus_estimate in self.surplus_estimates.items()}
        self.replay = lru_cache(maxsize=16)(self._replay)

    def _replay(self, budget):
        return compare(self.surplus_estimate_model, self.handoff_check_report, self.shelf_tag_population.handoff_check_holdout, self.donation_round_capacity(budget)).json()

    def donation_round_capacity(self, budget):
        if not isinstance(budget, int) or not 0 <= budget <= 150:
            raise ValueError('budget_out_of_range')
        return DonationRoundCapacity(budget, CHANNEL_LIMITS, AREA_LIMIT)

    def donation_round(self, budget=DEFAULT_BUDGET):
        donation_round_capacity = self.donation_round_capacity(budget)
        choices = [propose_donation_round_line(row, self.forecasts[key], self.pickup_amendment_window.pickup_amendment_frozen_at) for key, row in self.active_shelf_tags.items()]
        donation_round = prepare_donation_round(choices, donation_round_capacity)
        audit = balance_donation_round(donation_round, donation_round_capacity)
        rows = []
        for item in donation_round.rows:
            key = item.propose_donation_round_line.key
            rows.append({**item.shelf_tag_reference(), **self.forecasts[key].serialize(),
                         'revision': self.active_shelf_tags[key].donation_revision, 'impact': self.active_shelf_tags[key].donation_priority,
                         'operational_evidence': donation_round_physical_readout(self.active_shelf_tags[key], self.forecasts[key].chosen, item, self.surplus_estimate_model.shelf_tag_reference)})
        return {'budget': budget, 'freeze': self.pickup_amendment_window.pickup_amendment_frozen_at.isoformat(), 'audit': audit,
                'model_validated': self.handoff_check_report.usable, 'rows': rows, 'districts': districts(donation_round)}

    def preview_donation_round(self, budget=DEFAULT_BUDGET):
        donation_round = self.donation_round(budget)
        return {'plan': donation_round, 'document': digest(donation_round), 'backcheck': self.handoff_check_report.serialize(),
                'replay': self.replay(budget), 'dataset': self.shelf_tag_population.counts(),
                'model': MODEL_LABEL, 'capacity_label': CAPACITY_LABEL, 'target': TARGET_NAME, 'channels': CHANNELS}

    def survey(self):
        return {'counts': self.shelf_tag_population.counts(), 'retries': self.shelf_tag_intake.shelf_tag_retries,
                'rejected': [asdict(entry) for entry in self.shelf_tag_intake.shelf_tag_rejections],
                'invalid_receipts': [asdict(entry) for entry in self.closeout_tally_rejections]}

    def detail(self, key):
        if key not in self.active_shelf_tags:
            evidence = trace_pickup_amendment(self.shelf_tag_population, key)
            return {'key': key, 'evidence': evidence} if evidence else None
        row = self.active_shelf_tags[key]
        measurements = {label: value for (_, label, *_), value in zip(SIGNALS, row.values, strict=True)}
        return {'key': key, 'area': row.store_zone, 'cohort': row.storefront_class, 'due_at': row.collection_limit.isoformat(),
                'evidence': trace_pickup_amendment(self.shelf_tag_population, key), 'measurements': measurements,
                'indicators': explain_indicators(self.surplus_estimate_model.shelf_tag_reference, row),
                'estimator': self.surplus_estimates[key].display(), 'review': self.forecasts[key].serialize()}

    def donation_round_channel_audit(self):
        from .donation_balance.service import operations_readout
        from .pickup_rounds.service import prepare_donation_round, propose_donation_round_line
        choices = [propose_donation_round_line(row, self.forecasts[key], self.pickup_amendment_window.pickup_amendment_frozen_at) for key, row in self.active_shelf_tags.items()]
        sheet = prepare_donation_round(choices, self.donation_round_capacity(DEFAULT_BUDGET))
        closeout_tally_outcomes = {key: surplus_estimate.value for key, surplus_estimate in self.surplus_estimates.items()}
        return operations_readout(sheet, closeout_tally_outcomes)

    def features(self):
        return describe_surplus_estimate_inputs(self.surplus_estimate_model.shelf_tag_reference)

    def surplus_estimate_stability(self, key):
        from .surplus_kernel.service import surplus_estimate_sensitivity
        shelf_tag = self.active_shelf_tags.get(key)
        return surplus_estimate_sensitivity(self.surplus_estimate_model, shelf_tag) if shelf_tag else None

    def stamps(self, key):
        from .closeout_clock.service import shelf_tag_offered_versions
        return shelf_tag_offered_versions(self.shelf_tag_population, self.shelf_tag_intake.records, key)

    def handoff_check_signal_summary(self):
        from .bread_features.service import drift_report
        from .charity_replay.service import handoff_check_register
        return {'population': drift_report(self.shelf_tag_population.surplus_estimate_training, self.active_shelf_tags.values()),
                'cohorts': handoff_check_register(self.active_shelf_tags.values(), self.surplus_estimates, self.handoff_check_report)}

    def alternatives(self, before, after):
        from .pickup_rounds.service import scenario
        donation_round_candidates = [propose_donation_round_line(row, self.forecasts[key], self.pickup_amendment_window.pickup_amendment_frozen_at) for key, row in self.active_shelf_tags.items()]
        return scenario(donation_round_candidates, self.donation_round_capacity(before), self.donation_round_capacity(after))
