/* Demonstration: separate two interleaved spirals.   train [model file] */
#include "nn.h"

#include <math.h>
#include <stdio.h>

enum { PER_CLASS = 200, N = 2 * PER_CLASS };

static void spirals(double x[N][2], double y[N][2], uint64_t seed) {
    for (int k = 0; k < N; k++) {
        int class = k % 2;
        double t = 0.25 + 2.75 * nn_random(&seed), angle = 3.141592653589793 * (t + class);
        x[k][0] = t / 3 * cos(angle) + 0.02 * (nn_random(&seed) - 0.5);
        x[k][1] = t / 3 * sin(angle) + 0.02 * (nn_random(&seed) - 0.5);
        y[k][0] = class == 0;
        y[k][1] = class == 1;
    }
}

static double accuracy(nn_network *network, double x[N][2], double y[N][2]) {
    int correct = 0;
    for (int k = 0; k < N; k++) {
        double p[2];
        nn_predict(network, x[k], p);
        correct += (p[1] > p[0]) == (y[k][1] > 0.5);
    }
    return 100.0 * correct / N;
}

int main(int argc, char **argv) {
    static double x[N][2], y[N][2], unseen_x[N][2], unseen_y[N][2];
    spirals(x, y, 1);
    spirals(unseen_x, unseen_y, 2);
    const size_t sizes[] = {2, 32, 32, 2};
    nn_network *network;
    nn_status status = nn_create(&network, sizes, 4, NN_TANH, NN_CROSS_ENTROPY, 3);
    for (int round = 1; round <= 4 && status == NN_OK; round++) {
        double loss;
        nn_training training = {.learning_rate = 0.01, .batch = 32, .epochs = 100, .seed = (uint64_t)round};
        status = nn_train(network, &x[0][0], &y[0][0], N, &training, &loss);
        printf("epoch %3d  loss %.4f  training data %5.1f %%  new data %5.1f %%\n", round * 100, loss, accuracy(network, x, y), accuracy(network, unseen_x, unseen_y));
    }
    if (status == NN_OK && argc > 1) status = nn_save(network, argv[1]);
    if (status != NN_OK) fprintf(stderr, "train: %s\n", nn_message(status));
    nn_free(network);
    return status == NN_OK ? 0 : 1;
}
