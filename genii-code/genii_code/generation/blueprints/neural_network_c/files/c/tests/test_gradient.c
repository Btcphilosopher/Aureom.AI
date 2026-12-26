/* Backpropagation against the definition of a derivative, for every activation and loss. */
#include "check.h"
#include "nn.h"

int main(void) {
    const size_t sizes[] = {3, 5, 4, 2};
    for (int hidden = NN_TANH; hidden <= NN_LINEAR; hidden++) {
        for (int loss = NN_CROSS_ENTROPY; loss <= NN_SQUARED_ERROR; loss++) {
            uint64_t seed = 42;
            nn_network *network;
            CHECK(nn_create(&network, sizes, 4, (nn_activation)hidden, (nn_loss)loss, 7) == NN_OK);
            double x[4][3], y[4][2];
            for (int k = 0; k < 4; k++) {
                for (int i = 0; i < 3; i++) x[k][i] = 2 * nn_random(&seed) - 1;
                y[k][0] = nn_random(&seed);
                y[k][1] = 1 - y[k][0];
            }
            size_t n = nn_parameter_count(network);
            CHECK(n == 4 * 5 + 6 * 4 + 5 * 2);
            double *gradient = malloc(n * sizeof *gradient), value, up, down;
            CHECK(gradient != NULL);
            CHECK(nn_evaluate(network, &x[0][0], &y[0][0], 4, &value, gradient) == NN_OK);
            double *p = nn_parameters(network);
            for (size_t i = 0; i < n; i++) {
                double kept = p[i], h = 1e-5;
                p[i] = kept + h;
                CHECK(nn_evaluate(network, &x[0][0], &y[0][0], 4, &up, NULL) == NN_OK);
                p[i] = kept - h;
                CHECK(nn_evaluate(network, &x[0][0], &y[0][0], 4, &down, NULL) == NN_OK);
                p[i] = kept;
                CHECK_NEAR(gradient[i], (up - down) / (2 * h), 1e-8);
            }
            free(gradient);
            nn_free(network);
        }
    }
    return 0;
}
