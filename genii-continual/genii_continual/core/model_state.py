"""Model state across stages and cycles.

Stages run separately (and may be interrupted), so the model being built in a cycle lives in checkpoints, never
only in memory:

* the **production** model – the version currently promoted (``model_versions.status = production``);
* the cycle's **candidate** – trained in the training stage, refined in relearning, judged in evaluation;
* the **learner state** of each version – replay buffer, EWC Fisher/anchor and dynamic-sampler losses – stored
  next to the checkpoint (``learning/state/<version>/``). It belongs to the model it protects: when a candidate is
  rejected, the next cycle starts from production *and production's learner state*, so nothing learned by the
  rejected candidate leaks forward.

The very first cycle starts from a freshly initialised model saved as the ``baseline`` version (seeded, so the
initial weights are reproducible); its scores are the reference for forward transfer.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ..common.ids import utcnow
from ..common.logging import get_logger
from ..infrastructure.model_adapter import make_model
from ..learning.elastic_consolidation import EWC
from ..learning.experience_replay import ReplayBuffer
from ..optimisation.training_optimizer import DynamicSampler

log = get_logger("model_state")

CONTROL_KEY = "model.state"


@dataclass
class LearnerState:
    replay: ReplayBuffer
    ewc: EWC
    sampler: DynamicSampler


class ModelState:
    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self.settings = rt.settings
        self.db = rt.db
        self.store = rt.store
        self.checkpoints = rt.checkpoints

    # ------------------------------------------------------------------------------------------- state record
    def state(self) -> dict[str, Any]:
        return self.db.get_control(CONTROL_KEY, {})

    def _set(self, **changes: Any) -> dict[str, Any]:
        state = {**self.state(), **changes, "updated_at": utcnow().isoformat()}
        self.db.set_control(CONTROL_KEY, state)
        return state

    def production_id(self) -> str | None:
        row = self.checkpoints.production()
        return row.id if row is not None else self.state().get("baseline")

    def candidate_id(self, cycle_id: str) -> str | None:
        state = self.state()
        return state.get("candidate") if state.get("candidate_cycle") == cycle_id else None

    # ------------------------------------------------------------------------------------------- models
    def new_model(self) -> Any:
        return make_model(self.settings)

    def ensure_baseline(self) -> str:
        state = self.state()
        if state.get("baseline"):
            return state["baseline"]
        model = self.new_model()
        mv = self.checkpoints.save(model, parent_id=None, cycle_id=None, config=self._model_config(),
                                   provenance={"kind": "baseline", "seed": self.settings.seed,
                                               "note": "freshly initialised weights"}, status="baseline")
        self.save_learner(mv, self.fresh_learner())
        self._set(baseline=mv)
        return mv

    def load(self, version_id: str) -> Any:
        model = self.new_model()
        self.checkpoints.load_into(model, version_id)
        return model

    def load_production(self) -> tuple[Any, str]:
        version = self.production_id() or self.ensure_baseline()
        return self.load(version), version

    def save_candidate(self, model: Any, cycle_id: str, parent_id: str, provenance: dict[str, Any],
                       learner: LearnerState, n_updated: int) -> str:
        previous = self.candidate_id(cycle_id)
        mv = self.checkpoints.save(model, parent_id=parent_id, cycle_id=cycle_id, config=self._model_config(),
                                   provenance=provenance, status="candidate", n_parameters_updated=n_updated)
        self.save_learner(mv, learner)
        if previous:
            self.checkpoints.set_status(previous, "superseded", decision={"superseded_by": mv})
        self._set(candidate=mv, candidate_cycle=cycle_id)
        return mv

    def _model_config(self) -> dict[str, Any]:
        return self.settings.learning.model.model_dump()

    # ------------------------------------------------------------------------------------------- learner state
    def fresh_learner(self) -> LearnerState:
        lc, oc = self.settings.learning, self.settings.optimisation
        return LearnerState(
            ReplayBuffer(lc.replay.capacity, lc.replay.priority_exponent,
                         max_synthetic_fraction=self.settings.synthetic.max_training_fraction, seed=self.settings.seed),
            EWC(lc.ewc.lambda_, lc.ewc.online_gamma, lc.ewc.fisher_samples),
            DynamicSampler(oc.well_represented_loss, oc.respot_check_fraction, enabled=oc.dynamic_sampling,
                           seed=self.settings.seed))

    def save_learner(self, version_id: str, learner: LearnerState) -> None:
        prefix = f"learning/state/{version_id}"
        learner.replay.save(self.store, f"{prefix}/replay.json")
        learner.ewc.save(self.store, f"{prefix}/ewc.pt")
        self.store.put(f"{prefix}/sampler.json", json.dumps(learner.sampler.state()).encode("utf-8"))

    def load_learner(self, version_id: str) -> LearnerState:
        learner = self.fresh_learner()
        prefix = f"learning/state/{version_id}"
        learner.replay.load(self.store, f"{prefix}/replay.json")
        learner.ewc.load(self.store, f"{prefix}/ewc.pt")
        if self.store.exists(f"{prefix}/sampler.json"):
            learner.sampler.load(json.loads(self.store.get(f"{prefix}/sampler.json")))
        return learner
