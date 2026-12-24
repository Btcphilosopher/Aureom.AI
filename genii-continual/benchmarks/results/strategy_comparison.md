# Continual-learning strategy comparison

15 tasks in arrival order, 40 steps per task, model 546,176 parameters, seed 20261223. Same initial weights for every strategy.

| strategy | components | avg accuracy | BWT | FWT | forgetting | holdout | fact probes (holdout) | seconds | efficiency | Pareto |
|---|---|---|---|---|---|---|---|---|---|---|
| distillation | distillation+replay | 0.7166 | -0.0806 | 0.3936 | 0.1089 | 0.7098 | 0.4074 | 62.3 | 0.6761 | ★ |
| combined | replay+ewc+lwf+curriculum | 0.7053 | -0.0804 | 0.3901 | 0.1037 | 0.6925 | 0.3333 | 71.8 | 0.5773 | ★ |
| replay | replay | 0.6921 | -0.1216 | 0.3812 | 0.1457 | 0.6740 | 0.2593 | 71.0 | 0.5728 |  |
| online | online | 0.4189 | -0.0173 | 0.2627 | 0.1083 | 0.4197 | 0.2037 | 8.0 | 3.0262 | ★ |
| lwf | lwf | 0.3704 | -0.4295 | 0.3253 | 0.4308 | 0.3714 | 0.2778 | 26.4 | 0.8080 |  |
| curriculum | curriculum | 0.1437 | -0.6461 | 0.2239 | 0.6465 | 0.1473 | 0.3148 | 26.9 | 0.2884 |  |
| ewc | ewc | 0.1380 | -0.6870 | 0.2440 | 0.6875 | 0.1489 | 0.3519 | 23.9 | 0.3099 |  |
| naive | naive | 0.1091 | -0.7047 | 0.2203 | 0.7050 | 0.1166 | 0.2963 | 22.3 | 0.2548 |  |
| lora | lora | 0.0940 | -0.1115 | 0.0795 | 0.1210 | 0.0902 | 0.1852 | 19.3 | 0.2472 |  |

BWT: mean change on earlier tasks after learning later ones (negative = forgetting). FWT: score on a task just before learning it, minus the initial model's. Efficiency: average-accuracy gain per compute-minute.
