/* XOR needs a hidden layer; a line needs only a slope. The network must learn both, for several seeds. */
#include "check.h"
#include "nn.h"

int main(void) {
    const double x[4][2] = {{0, 0}, {0, 1}, {1, 0}, {1, 1}}, y[4][2] = {{1, 0}, {0, 1}, {0, 1}, {1, 0}};
    const size_t sizes[] = {2, 8, 2};
    for (uint64_t seed = 1; seed <= 5; seed++) {
        nn_network *network;
        double loss, p[2];
        CHECK(nn_create(&network, sizes, 3, NN_TANH, NN_CROSS_ENTROPY, seed) == NN_OK);
        nn_training training = {.learning_rate = 0.02, .batch = 4, .epochs = 1500, .seed = seed};
        CHECK(nn_train(network, &x[0][0], &y[0][0], 4, &training, &loss) == NN_OK);
        for (int k = 0; k < 4; k++) {
            CHECK(nn_predict(network, x[k], p) == NN_OK);
            CHECK_NEAR(p[0] + p[1], 1, 1e-12);
            CHECK(p[y[k][1] > 0] > 0.95);
        }
        nn_free(network);
    }

    double inputs[64], targets[64], loss, output;
    for (int k = 0; k < 64; k++) {
        inputs[k] = k / 32.0 - 1;
        targets[k] = 3 * inputs[k] - 0.5;
    }
    const size_t line[] = {1, 1};
    nn_network *network;
    CHECK(nn_create(&network, line, 2, NN_LINEAR, NN_SQUARED_ERROR, 1) == NN_OK);
    nn_training training = {.learning_rate = 0.02, .batch = 16, .epochs = 800, .seed = 1};
    CHECK(nn_train(network, inputs, targets, 64, &training, &loss) == NN_OK);
    CHECK(nn_predict(network, &(double){0.25}, &output) == NN_OK);
    CHECK_NEAR(output, 0.25, 1e-3);
    nn_free(network);
    return 0;
}
