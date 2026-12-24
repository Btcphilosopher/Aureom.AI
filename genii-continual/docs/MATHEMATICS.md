# Mathematics of GENII-CONTINUAL

Notation: M(t) is the production model after cycle t, and D(t) the data that arrived during cycle t. Scores are on [0, 1], and higher is better.

## 1. The update

```
M(t+1) = R( M(t), C(D), K(D), S(D) )
```

| symbol | stage | implementation |
|---|---|---|
| C(D) | compression | lossless archive plus the representation selected by the criteria in §3 |
| K(D) | synthesis | knowledge-graph facts with an epistemic status (§4) |
| S(D) | synthetic expansion | quality-controlled synthetic examples, labelled and capped (§7) |
| R | training, relearning and promotion | §5 and §6. R returns M(t) unchanged when a gate fails. |

## 2. Objective

```
J = αI + βG + γR + δE − λF − μC
```

| term | definition | default weight |
|---|---|---|
| I, retention | mean retention score over tasks learned before this cycle (fact tasks: train-probe accuracy; record tasks: fixed retention sample) | α = 1 |
| G, generalisation | mean holdout score over all tasks (holdout records never trained on) | β = 1 |
| R, retrieval | recall@5 of semantic memory for fact queries (subject + relation → fact) | γ = 0.5 |
| E, benchmarks | mean score on the frozen benchmark suites (versions never change once created) | δ = 1 |
| F, forgetting | mean over earlier tasks of max(0, best score ever − current retention) | λ = 2 |
| C, compute | compute seconds of the cycle ÷ `objective.compute_budget_seconds` | μ = 0.1 |

A language-model score converts mean token cross-entropy L (in nats) to [0, 1]:

```
score(L) = clip(1 − L / ln 256, 0, 1)
```

ln 256 is the loss of a uniform byte distribution, so score 0 means the model is no better than chance. Probe items (multiple choice) score 1 if the option with the highest likelihood is the right answer.

A missing term (for example, no earlier tasks in cycle 1) contributes 0 and is listed under `missing`. It is never imputed.

## 3. Compression selection

For each dataset version every method m yields:
- storage ratio ρ_m = original bytes / compressed bytes;
- reconstruction error ε_m: 0 for lossless; normalised RMSE for numeric data;
- semantic retention σ_m: mean cosine similarity between original and reconstructed embeddings;
- retrieval accuracy a_m: top-1 recall of original records from their compressed representation;
- downstream score u_m: the utility of a model fit on reconstructed data, relative to one fit on the original.

A representation is only as good as its worst loss. Its retention is

```
retention_m = 1                                                   (lossless, verified byte-exact)
retention_m = min( σ_m, a_m, u_m, 1 − ε_m )   over the measures that apply   (lossy)
```

Selection picks the highest ratio among the representations with retention_m ≥ 0.9, with ties broken by retention:

```
m* = argmax_{m : retention_m ≥ 0.9} ( ρ_m, retention_m )
```

If none qualifies, the most faithful representation is kept. A smaller representation never wins on size alone, and the lossless archive is stored regardless of the selection.

## 4. Knowledge synthesis

**Statuses.** Every claim and edge carries one of:
- `source_asserted`, `corroborated`, `verified`: established facts, and trainable;
- `statistical_association`, `hypothesis`, `contested`, `rejected`, `synthetic`: not trainable as facts.

**Corroboration.** A claim becomes corroborated when ≥ `corroboration_sources` independent datasets agree, after unit conversion, within relative tolerance `numeric_tolerance`. Disagreeing claims are all kept and marked contested.

**Confidence.** Each independent supporting source with confidence c_i updates a claim by noisy-OR, so after n sources

```
confidence = 1 − ∏ (1 − c_i)
```

**Associations.**
- Pearson and Spearman correlations with Benjamini–Hochberg control at q = `significance_alpha`.
- Normalised mutual information NMI = I(X;Y) / √(H(X)H(Y)), with numeric variables binned by quantiles. It is tested with the G-statistic G = 2nI ~ χ² with (r−1)(c−1) degrees of freedom, and kept above `mutual_information_min`.
- For time-ordered data, a Granger F-test up to `granger_max_lag`.

These become `statistical_association` edges; Granger results also become `hypothesis` statements ("may cause"). They are never promoted to facts without new evidence.

## 5. Learning

**Step allocation.** Task k, with n_k training examples and current loss L_k, gets steps in proportion to

```
w_k = max(0, L_k − L_wr) · √n_k
```

where L_wr is the loss below which data is "well represented" and skipped. A spot-check fraction is still re-checked each cycle.

**Time budgets.** Steps are also bounded by the time available:

```
steps ≤ 0.8 · (deadline − now) / s̄
```

where s̄ is the measured moving average of seconds per step. Each task gets a share of the remaining window in proportion to its allocated steps. Its deadline first reserves the measured costs of scoring, of end-of-task consolidation and of checkpointing.

**Experience replay.** Item i is sampled with priority-proportional probability and weighted for importance:

```
P(i) = (p_i + ε)^a / Σ_j (p_j + ε)^a           (a = replay.priority_exponent)
w_i  = (N · P(i))^(−β) / max_j w_j              (β annealed towards 1)
```

Replay fills `replay.ratio` of each batch.

**Elastic weight consolidation (online).**

```
L = L_task + (λ_EWC / 2) Σ_θ F_θ (θ − θ*)²
F ← γ F + F_new      (diagonal empirical Fisher on fisher_samples examples)
```

The anchor θ* is the weights after the last consolidated task.

**Learning without forgetting.** The pre-task model is a frozen teacher q_T and the student is p_T, both at temperature T:

```
L_LwF = w · T² · KL( q_T ‖ p_T )
```

The KL is taken over the completion tokens of the current batch.

**Distillation.** Same form, with the teacher being the frozen model before the update (or a larger GENII model through an adapter) and `distillation.weight`.

**LoRA.** For targeted weights:

```
W' = W + (α/r) · B A
```

with A ∈ ℝ^{r×d} and B ∈ ℝ^{d×r} (B starts at zero). Only A and B train. They are merged into W before the candidate is saved; EWC uses canonical parameter names, so its anchors survive the merge.

**Curriculum.** Examples are ordered by difficulty (current loss). At training progress t ∈ [0, 1] the visible fraction is g(t):
- root: √(s² + (1 − s²) t)
- linear: s + (1 − s) t
- step: s, then 1 after half of training

## 6. Forgetting, transfer and promotion

**Accuracy matrix.** R[i, j] is the score on task j after learning task i. Each row also scores the next task before it is learned. With T tasks and b_j the initial model's score:

```
ACC = (1/T) Σ_j R[T, j]
BWT = (1/(T−1)) Σ_{j<T} ( R[T, j] − R[j, j] )        (< 0: forgetting)
FWT = (1/(T−1)) Σ_{j>1} ( R[j−1, j] − b_j )
Forgetting = (1/(T−1)) Σ_{j<T} max_{i<T} ( R[i, j] − R[T, j] )
```

**Forgetting detection.** For each task, the reference is the best accepted model for that task, or the production model. A drop d = s_ref − s_cand counts as forgetting when d > tolerance and a one-sided test rejects "no drop" at α:
- probe tasks use a two-proportion z-test;
- language-model scores use z = d / se, with se = 0.5 / (ln 256 · √n). Per-example losses vary by about 0.5 nats.

**Promotion gates.** All must pass:
1. **No task regression:** no earlier task drops by more than `max_task_regression` with significance.
2. **Objective gain:** J_candidate ≥ J_production + `min_objective_gain`.
3. **Independent validation:**
   - both checkpoints are reloaded from disk into fresh models, and their parameter hashes must match the recorded ones;
   - every frozen benchmark item is scored separately;
   - the per-item difference d = candidate − production is tested with a paired Wilcoxon signed-rank test, in R (`wilcox.test`, paired) or the equivalent SciPy test;
   - the candidate fails if mean(d) < 0 and p < `validation_alpha`. A paired t-test is reported alongside.

**Retention estimate.** The statistics engine also reports a Bayesian retention estimate: a Beta(1 + successes, 1 + failures) posterior over probe correctness, with its 95 % credible interval. Monte-Carlo draws from the current and previous posteriors give P(improved) = P(r_new > r_old), the expected change, and P(r_old − r_new > tolerance).

## 7. Synthetic data quality

For a batch S generated from real data X:

| check | method | consequence |
|---|---|---|
| fabrication | each derived fact is checked against established KG claims | contradicting rows are dropped |
| implausibility | physical plausibility rules | implausible rows are dropped |
| unverifiable claims | derived text claims the graph has no support for | dropped from training |
| copying | distance to closest record, DCR(s) = min_x ‖s − x‖ in standardised space. A row with DCR below `min_distance_to_record` × the median holdout-to-train nearest-neighbour distance counts as a copy. | copies are dropped |
| drift | per column: Kolmogorov–Smirnov with a scaled Wasserstein-1 effect size for numeric columns, χ² with total variation for categorical columns, at `drift_alpha` | drifted columns are reported |
| collapse | density and coverage (Naeem et al., 2020; k = 5 nearest-neighbour balls) and the fraction of unique rows | batches below `min_coverage` are rejected |
| utility | train on synthetic, test on real: a ridge model predicts each numeric column from the others, trained on synthetic rows and scored (R²) on held-out real rows, against the same model trained on real rows | a batch more than 0.25 R² below real is rejected |

Approved rows are labelled `synthetic` with their batch id and generator. At most `max_training_fraction` of any training mix is synthetic.

## 8. Scheduling

**Windows.** Each stage s has a configured window w_s (scaled so the windows fill the cycle). A stage with known demand d_s = n_s τ_s gets

```
ŵ_s = min( 2 w_s,  max( min_window_fraction · w_s,  1.5 d_s ) )
```

Here n_s is the expected work units and τ_s the measured seconds per unit, from completed stage runs. Stages without a measurement share the rest, and all windows are rescaled to fill the 24 hours. When a stage ends early, the remaining time is redistributed over the stages after it.

**Clocks.** In accelerated mode virtual time runs at `time_scale` × real time. Stage deadlines are converted to real time, so every budget in §5 shrinks with the scale.

## 9. Deterministic kernels (Rust and Python)

| kernel | definition |
|---|---|
| SplitMix64 | the standard 64-bit mixer, used for every seeded table |
| FNV-1a (32-bit) | shingle hashing |
| MinHash | h_k(x) = (a_k · fnv(x) + b_k) mod (2³¹ − 1), with a_k, b_k drawn from SplitMix64(seed); signature = min over shingles |
| content-defined chunking | gear rolling hash h_i = (h_{i−1} ≪ 1) + G[b_i]; boundary where h_i & mask = 0, with the mask's top ⌊log₂ avg⌉ bits set; min/max chunk sizes enforced |
| numeric codec | delta then zig-zag: z = (d ≪ 1) ⊕ (d ≫ 63) |

Both implementations produce identical output (see `tests/test_native.py`).
