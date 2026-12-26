/* Invalid requests are refused, extreme values stay finite, equal seeds give equal networks. */
#include "check.h"
#include "nn.h"

int main(void) {
    nn_network *network, *twin;
    const size_t sizes[] = {2, 3, 2}, empty[] = {2, 0, 2};
    CHECK(nn_create(&network, sizes, 1, NN_TANH, NN_CROSS_ENTROPY, 1) == NN_BAD_ARGUMENT);
    CHECK(nn_create(&network, empty, 3, NN_TANH, NN_CROSS_ENTROPY, 1) == NN_BAD_ARGUMENT);
    CHECK(nn_create(NULL, sizes, 3, NN_TANH, NN_CROSS_ENTROPY, 1) == NN_BAD_ARGUMENT);
    CHECK(nn_create(&network, sizes, 3, NN_TANH, NN_CROSS_ENTROPY, 1) == NN_OK);
    CHECK(nn_create(&twin, sizes, 3, NN_TANH, NN_CROSS_ENTROPY, 1) == NN_OK);
    for (size_t i = 0; i < nn_parameter_count(network); i++) CHECK(nn_parameters(network)[i] == nn_parameters(twin)[i]);

    for (size_t i = 0; i < nn_parameter_count(network); i++) nn_parameters(network)[i] *= 1e6;
    double p[2], loss;
    CHECK(nn_predict(network, (double[]){1, -1}, p) == NN_OK);
    CHECK(isfinite(p[0]) && isfinite(p[1]));
    CHECK_NEAR(p[0] + p[1], 1, 1e-12);
    CHECK(nn_evaluate(network, (double[]){1, -1}, (double[]){p[0] > p[1] ? 0 : 1, p[0] > p[1] ? 1 : 0}, 1, &loss, NULL) == NN_OK);
    CHECK(isfinite(loss) && loss > 0);

    nn_training training = {.learning_rate = 0, .batch = 1, .epochs = 1};
    CHECK(nn_train(twin, (double[]){1, 1}, (double[]){1, 0}, 1, &training, NULL) == NN_BAD_ARGUMENT);
    CHECK(nn_train(twin, (double[]){NAN, 1}, (double[]){1, 0}, 1, &(nn_training){.learning_rate = 0.1, .batch = 1, .epochs = 2}, NULL) == NN_DIVERGED);
    nn_free(network);
    nn_free(twin);
    nn_free(NULL);
    return 0;
}
