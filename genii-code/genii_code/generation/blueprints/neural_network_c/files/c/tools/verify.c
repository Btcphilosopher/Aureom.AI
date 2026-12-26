/* Independent checks with answers known without this code, as JSON. Exit code 1 when one fails.
 *
 * A linear network with squared error is ordinary least squares, whose exact solution follows from the
 * normal equations. The gradient is compared with fourth-order finite differences on a deeper network. */
#include "nn.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>

static double least_squares_error(void) {
    enum { N = 200 };
    static double x[N], y[N];
    uint64_t seed = 77;
    double sx = 0, sy = 0, sxx = 0, sxy = 0;
    for (int k = 0; k < N; k++) {
        x[k] = 2 * nn_random(&seed) - 1;
        y[k] = -1.7 * x[k] + 0.4 + 0.3 * (nn_random(&seed) - 0.5);
        sx += x[k];
        sy += y[k];
        sxx += x[k] * x[k];
        sxy += x[k] * y[k];
    }
    double a = (N * sxy - sx * sy) / (N * sxx - sx * sx), b = (sy - a * sx) / N;
    nn_network *network;
    if (nn_create(&network, (size_t[]){1, 1}, 2, NN_LINEAR, NN_SQUARED_ERROR, 1) != NN_OK) return INFINITY;
    nn_status status = NN_OK;
    for (double rate = 0.05; rate > 1e-6 && status == NN_OK; rate /= 4)
        status = nn_train(network, x, y, N, &(nn_training){.learning_rate = rate, .batch = N, .epochs = 800, .seed = 1}, NULL);
    double *p = nn_parameters(network), error = status == NN_OK ? fmax(fabs(p[0] - a), fabs(p[1] - b)) : INFINITY;
    nn_free(network);
    return error;
}

static double gradient_error(void) {
    nn_network *network;
    uint64_t seed = 5;
    double x[6][4], y[6][3] = {{0}}, value, worst = 0;
    if (nn_create(&network, (size_t[]){4, 7, 6, 5, 3}, 5, NN_TANH, NN_CROSS_ENTROPY, 11) != NN_OK) return INFINITY;
    for (int k = 0; k < 6; k++) {
        for (int i = 0; i < 4; i++) x[k][i] = 2 * nn_random(&seed) - 1;
        y[k][k % 3] = 1;
    }
    size_t n = nn_parameter_count(network);
    double *gradient = malloc(n * sizeof *gradient), *p = nn_parameters(network);
    if (!gradient) return INFINITY;
    nn_evaluate(network, &x[0][0], &y[0][0], 6, &value, gradient);
    for (size_t i = 0; i < n; i++) {
        const double h = 1e-3, steps[4] = {2, 1, -1, -2}, weights[4] = {-1, 8, -8, 1};
        double kept = p[i], sum = 0;
        for (int s = 0; s < 4; s++) {
            p[i] = kept + steps[s] * h;
            nn_evaluate(network, &x[0][0], &y[0][0], 6, &value, NULL);
            sum += weights[s] * value;
        }
        p[i] = kept;
        worst = fmax(worst, fabs(gradient[i] - sum / (12 * h)));
    }
    free(gradient);
    nn_free(network);
    return worst;
}

int main(void) {
    double fit = least_squares_error(), gradient = gradient_error();
    int fit_ok = fit < 1e-4, gradient_ok = gradient < 1e-10;
    printf("{\"checks\": [{\"name\": \"linear network against the exact least-squares solution\", \"measured\": %.3g, \"limit\": 1e-4, \"unit\": \"parameter error\", \"ok\": %s}, "
           "{\"name\": \"gradient against fourth-order finite differences\", \"measured\": %.3g, \"limit\": 1e-10, \"unit\": \"absolute error\", \"ok\": %s}]}\n",
           fit, fit_ok ? "true" : "false", gradient, gradient_ok ? "true" : "false");
    return fit_ok && gradient_ok ? 0 : 1;
}
