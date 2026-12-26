/* Speed of training and prediction, as JSON. */
#define _POSIX_C_SOURCE 199309L
#include "nn.h"

#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + 1e-9 * (double)t.tv_nsec;
}

static int compare(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

int main(void) {
    enum { N = 256, IN = 64, OUT = 10, RUNS = 15 };
    static double x[N][IN], y[N][OUT], p[OUT], train[RUNS], predict[RUNS];
    uint64_t seed = 1;
    for (int k = 0; k < N; k++) {
        for (int i = 0; i < IN; i++) x[k][i] = nn_random(&seed);
        y[k][k % OUT] = 1;
    }
    nn_network *network;
    if (nn_create(&network, (size_t[]){IN, 128, 128, OUT}, 4, NN_RELU, NN_CROSS_ENTROPY, 1) != NN_OK) return 1;
    for (int r = 0; r < RUNS; r++) {
        double start = now();
        if (nn_train(network, &x[0][0], &y[0][0], N, &(nn_training){.learning_rate = 1e-4, .batch = 32, .epochs = 1, .seed = 1}, NULL) != NN_OK) return 1;
        train[r] = now() - start;
        start = now();
        for (int k = 0; k < N; k++) nn_predict(network, x[k], p);
        predict[r] = now() - start;
    }
    qsort(train, RUNS, sizeof *train, compare);
    qsort(predict, RUNS, sizeof *predict, compare);
    printf("{\"benchmarks\": [{\"name\": \"train_epoch_256\", \"seconds\": %.9f, \"runs\": %d}, {\"name\": \"predict_256\", \"seconds\": %.9f, \"runs\": %d}]}\n", train[RUNS / 2], RUNS, predict[RUNS / 2], RUNS);
    nn_free(network);
    return 0;
}
