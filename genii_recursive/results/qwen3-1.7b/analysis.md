# Statistical analysis

Written by `r/analyse.R` from 24 problems, each solved by every system.

## Accuracy

Intervals are 95% Wilson intervals.

| System | Right | Accuracy | Interval | Tokens each |
|---|---|---|---|---|
| A single pass | 12 of 24 | 50% | 31% to 69% | 386 |
| B self-revision | 13 of 24 | 54% | 35% to 72% | 1,825 |
| V majority vote | 16 of 24 | 67% | 47% to 82% | 1,713 |
| C recursive | 15 of 24 | 62% | 43% to 79% | 3,850 |
| D parallel | 13 of 24 | 54% | 35% to 72% | 1,830 |
| E full | 17 of 24 | 71% | 51% to 85% | 7,555 |

## By kind of problem

Programming tasks have no kinds, so each of them counts as new or seen by itself.

| System | analytical | mathematics | programming | science | Kinds seen in training | New kinds |
|---|---|---|---|---|---|---|
| A single pass | 33% of 6 | 83% of 6 | 33% of 6 | 50% of 6 | 33% of 9 | 60% of 15 |
| B self-revision | 50% of 6 | 83% of 6 | 33% of 6 | 50% of 6 | 44% of 9 | 60% of 15 |
| V majority vote | 83% of 6 | 83% of 6 | 33% of 6 | 67% of 6 | 89% of 9 | 53% of 15 |
| C recursive | 50% of 6 | 100% of 6 | 33% of 6 | 67% of 6 | 56% of 9 | 67% of 15 |
| D parallel | 33% of 6 | 100% of 6 | 50% of 6 | 33% of 6 | 44% of 9 | 60% of 15 |
| E full | 50% of 6 | 83% of 6 | 83% of 6 | 67% of 6 | 67% of 9 | 73% of 15 |

## Against the single pass

Difference in percentage points, with a bootstrap interval over problems. p is McNemar's exact test, corrected for testing
several systems (Holm). The chance is the posterior probability that the system wins more of the problems on which the two differ.
The last column is the number of problems that a difference of this size needs to be found with 80% power.

| System | Difference | Interval | Only it is right | Only A is right | p | Chance | Problems needed |
|---|---|---|---|---|---|---|---|
| B self-revision | +4 | +0 to +12 | 1 | 0 | 1.000 | 75% | 391 |
| V majority vote | +17 | -4 to +38 | 5 | 1 | 0.898 | 94% | 84 |
| C recursive | +12 | +0 to +25 | 3 | 0 | 0.898 | 94% | 85 |
| D parallel | +4 | -8 to +17 | 2 | 1 | 1.000 | 69% | 783 |
| E full | +21 | -4 to +42 | 7 | 2 | 0.898 | 95% | 77 |

## What each further cycle adds

Percentage points of accuracy, with a bootstrap interval over problems.

| System | Cycle | Before | After | Gain | Interval | Repaired | Broken | Extra tokens |
|---|---|---|---|---|---|---|---|---|
| B self-revision | 1 | 50% | 50% | +0 | +0 to +0 | 0 | 0 | 656 |
| B self-revision | 2 | 50% | 54% | +4 | +0 to +12 | 1 | 0 | 629 |
| B self-revision | 3 | 54% | 54% | +0 | +0 to +0 | 0 | 0 | 152 |
| C recursive | 1 | 50% | 62% | +12 | +0 to +25 | 3 | 0 | 1,052 |
| C recursive | 2 | 62% | 67% | +4 | +0 to +12 | 1 | 0 | 1,027 |
| C recursive | 3 | 67% | 62% | -4 | -12 to +0 | 0 | 1 | 764 |
| E full | 1 | 71% | 71% | +0 | +0 to +0 | 0 | 0 | 2,036 |
| E full | 2 | 71% | 75% | +4 | +0 to +12 | 1 | 0 | 1,637 |
| E full | 3 | 75% | 71% | -4 | -12 to +0 | 0 | 1 | 442 |

## Rewriting, and deciding whether to keep it

Counted over single rewrites. The systems C and E verify a rewrite and may refuse it; B always takes it.

| System | Rewrites | Wrong before | Repaired | of these kept | Right before | Broken | of these kept  |
|---|---|---|---|---|---|---|---|
| B self-revision | 54 | 27 | 1 | 1 | 27 | 0 | 0 |
| C recursive | 48 | 22 | 5 | 4 | 26 | 7 | 1 |
| E full | 58 | 28 | 3 | 3 | 30 | 5 | 0 |

## Calibration

A and B state their own confidence, V uses the share of its votes, C, D and E use the evidence model fitted to training problems.
Ranking is the chance that a right answer has a higher confidence than a wrong one; 50% is guessing. The slope of the Bayesian
recalibration is 1 for a well-calibrated system, and below 1 when the confidence is more extreme than the evidence allows.

| System | Confidence | Accuracy | Too sure by | Interval | Brier | Ranking | Slope |
|---|---|---|---|---|---|---|---|
| A single pass | 67% | 48% | +19 | -1 to +39 | 0.27 | 69% | 0.90 (0.20 to 1.72) |
| B self-revision | 71% | 52% | +18 | -1 to +38 | 0.28 | 55% | 0.82 (0.12 to 1.64) |
| V majority vote | 69% | 67% | +2 | -16 to +20 | 0.20 | 69% | 0.81 (0.28 to 1.52) |
| C recursive | 57% | 62% | -6 | -23 to +11 | 0.17 | 81% | 1.06 (0.45 to 1.80) |
| D parallel | 59% | 54% | +5 | -10 to +20 | 0.14 | 93% | 1.42 (0.68 to 2.21) |
| E full | 73% | 71% | +2 | -17 to +21 | 0.22 | 59% | 0.72 (0.10 to 1.35) |

