#include "nn.h"

#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { MAX_LAYERS = 64 };
static const size_t MAX_WIDTH = 1u << 20;

struct nn_network {
    size_t count; /* layers including the input */
    size_t sizes[MAX_LAYERS];
    nn_activation hidden;
    nn_loss loss;
    size_t parameters;
    double *values;      /* parameters: for each layer its weights (row per unit), then its biases */
    double *activations; /* outputs of every layer for the current example */
    double *deltas;      /* derivative of the loss with respect to each unit's input */
    size_t units;
};

static double activate(nn_activation kind, double x) {
    switch (kind) {
    case NN_TANH: return tanh(x);
    case NN_RELU: return x > 0 ? x : 0;
    case NN_SIGMOID: return 1 / (1 + exp(-x));
    default: return x;
    }
}

/* Derivative of the activation, expressed through its output. */
static double slope(nn_activation kind, double y) {
    switch (kind) {
    case NN_TANH: return 1 - y * y;
    case NN_RELU: return y > 0 ? 1 : 0;
    case NN_SIGMOID: return y * (1 - y);
    default: return 1;
    }
}

nn_status nn_create(nn_network **out, const size_t *sizes, size_t count, nn_activation hidden, nn_loss loss, uint64_t seed) {
    if (!out || !sizes || count < 2 || count > MAX_LAYERS || hidden < NN_TANH || hidden > NN_LINEAR || loss < NN_CROSS_ENTROPY || loss > NN_SQUARED_ERROR)
        return NN_BAD_ARGUMENT;
    *out = NULL;
    size_t parameters = 0, units = 0;
    for (size_t l = 0; l < count; l++) {
        if (sizes[l] == 0 || sizes[l] > MAX_WIDTH) return NN_BAD_ARGUMENT;
        units += sizes[l];
        /* Widths are at most 2^20, so one product fits; the sum is checked. */
        if (l > 0 && __builtin_add_overflow(parameters, (sizes[l - 1] + 1) * sizes[l], &parameters)) return NN_BAD_ARGUMENT;
    }
    nn_network *network = calloc(1, sizeof *network);
    if (!network) return NN_NO_MEMORY;
    network->count = count;
    network->hidden = hidden;
    network->loss = loss;
    network->parameters = parameters;
    network->units = units;
    memcpy(network->sizes, sizes, count * sizeof *sizes);
    network->values = calloc(parameters, sizeof(double));
    network->activations = calloc(units, sizeof(double));
    network->deltas = calloc(units, sizeof(double));
    if (!network->values || !network->activations || !network->deltas) {
        nn_free(network);
        return NN_NO_MEMORY;
    }
    /* Glorot initialisation keeps the signal at the same scale from layer to layer; He's variant suits ReLU. */
    double *p = network->values;
    for (size_t l = 1; l < count; l++) {
        double fan = hidden == NN_RELU ? (double)sizes[l - 1] : 0.5 * (double)(sizes[l - 1] + sizes[l]);
        double limit = sqrt((hidden == NN_RELU ? 6.0 : 3.0) / fan);
        for (size_t i = 0; i < sizes[l - 1] * sizes[l]; i++) *p++ = limit * (2 * nn_random(&seed) - 1);
        p += sizes[l]; /* biases start at zero */
    }
    *out = network;
    return NN_OK;
}

void nn_free(nn_network *network) {
    if (!network) return;
    free(network->values);
    free(network->activations);
    free(network->deltas);
    free(network);
}

size_t nn_inputs(const nn_network *network) { return network->sizes[0]; }
size_t nn_outputs(const nn_network *network) { return network->sizes[network->count - 1]; }
size_t nn_parameter_count(const nn_network *network) { return network->parameters; }
double *nn_parameters(nn_network *network) { return network->values; }

static void softmax(double *x, size_t n) {
    double top = x[0], sum = 0;
    for (size_t i = 1; i < n; i++) top = fmax(top, x[i]);
    for (size_t i = 0; i < n; i++) sum += x[i] = exp(x[i] - top); /* subtracting the largest prevents overflow */
    for (size_t i = 0; i < n; i++) x[i] /= sum;
}

/* Runs the network and returns its output, which stays valid until the next call. */
static const double *forward(nn_network *network, const double *input) {
    double *previous = network->activations;
    const double *p = network->values;
    memcpy(previous, input, network->sizes[0] * sizeof *input);
    for (size_t l = 1; l < network->count; l++) {
        size_t in = network->sizes[l - 1], width = network->sizes[l];
        int last = l == network->count - 1;
        double *current = previous + in;
        const double *biases = p + in * width;
        for (size_t j = 0; j < width; j++) {
            double sum = biases[j];
            for (size_t i = 0; i < in; i++) sum += p[j * in + i] * previous[i];
            current[j] = last ? sum : activate(network->hidden, sum);
        }
        if (last && network->loss == NN_CROSS_ENTROPY) softmax(current, width);
        p = biases + width;
        previous = current;
    }
    return previous;
}

nn_status nn_predict(nn_network *network, const double *input, double *output) {
    if (!network || !input || !output) return NN_BAD_ARGUMENT;
    memcpy(output, forward(network, input), nn_outputs(network) * sizeof *output);
    return NN_OK;
}

/* Adds one example's gradient, scaled by `share`, and returns its loss. */
static double accumulate(nn_network *network, const double *input, const double *target, double share, double *gradient) {
    const double *output = forward(network, input);
    size_t outputs = nn_outputs(network);
    double loss = 0;
    /* For both losses the derivative at the output units is simply the error. */
    double *delta = network->deltas + network->units - outputs;
    for (size_t j = 0; j < outputs; j++) {
        double error = output[j] - target[j];
        loss += network->loss == NN_CROSS_ENTROPY ? -target[j] * log(output[j] < DBL_MIN ? DBL_MIN : output[j]) : 0.5 * error * error;
        delta[j] = error;
    }
    if (!gradient) return loss;
    size_t offset = network->parameters;
    const double *layer = network->activations + network->units - outputs;
    for (size_t l = network->count - 1; l > 0; l--) {
        size_t in = network->sizes[l - 1], width = network->sizes[l];
        offset -= (in + 1) * width;
        const double *weights = network->values + offset;
        double *g = gradient + offset;
        const double *below = layer - in;
        for (size_t j = 0; j < width; j++) {
            for (size_t i = 0; i < in; i++) g[j * in + i] += share * delta[j] * below[i];
            g[in * width + j] += share * delta[j];
        }
        double *next = delta - in;
        if (l > 1) {
            memset(next, 0, in * sizeof *next);
            for (size_t j = 0; j < width; j++)
                for (size_t i = 0; i < in; i++) next[i] += weights[j * in + i] * delta[j];
            for (size_t i = 0; i < in; i++) next[i] *= slope(network->hidden, below[i]);
        }
        delta = next;
        layer = below;
    }
    return loss;
}

nn_status nn_evaluate(nn_network *network, const double *inputs, const double *targets, size_t n, double *loss, double *gradient) {
    if (!network || !inputs || !targets || n == 0 || !loss) return NN_BAD_ARGUMENT;
    if (gradient) memset(gradient, 0, network->parameters * sizeof *gradient);
    double sum = 0;
    for (size_t k = 0; k < n; k++)
        sum += accumulate(network, inputs + k * nn_inputs(network), targets + k * nn_outputs(network), 1.0 / (double)n, gradient);
    *loss = sum / (double)n;
    return isfinite(*loss) ? NN_OK : NN_DIVERGED;
}

nn_status nn_train(nn_network *network, const double *inputs, const double *targets, size_t n, const nn_training *t, double *loss) {
    if (!network || !inputs || !targets || n == 0 || !t || !(t->learning_rate > 0) || !(t->weight_decay >= 0) || t->batch == 0 || t->epochs == 0)
        return NN_BAD_ARGUMENT;
    size_t m = network->parameters;
    double *memory = calloc(m, 3 * sizeof(double));
    size_t *order = malloc(n * sizeof *order);
    if (!memory || !order) {
        free(memory);
        free(order);
        return NN_NO_MEMORY;
    }
    double *gradient = memory, *mean = memory + m, *square = memory + 2 * m;
    double decay1 = 1, decay2 = 1, epoch_loss = 0;
    uint64_t state = t->seed;
    nn_status status = NN_OK;
    for (size_t k = 0; k < n; k++) order[k] = k;
    for (size_t epoch = 0; epoch < t->epochs && status == NN_OK; epoch++) {
        for (size_t k = n - 1; k > 0; k--) {
            size_t other = (size_t)(nn_random(&state) * (double)(k + 1)), kept = order[k];
            order[k] = order[other];
            order[other] = kept;
        }
        epoch_loss = 0;
        for (size_t start = 0; start < n; start += t->batch) {
            size_t size = t->batch < n - start ? t->batch : n - start;
            memset(gradient, 0, m * sizeof *gradient);
            for (size_t k = start; k < start + size; k++)
                epoch_loss += accumulate(network, inputs + order[k] * nn_inputs(network), targets + order[k] * nn_outputs(network), 1.0 / (double)size, gradient);
            decay1 *= 0.9;
            decay2 *= 0.999;
            for (size_t i = 0; i < m; i++) {
                mean[i] = 0.9 * mean[i] + 0.1 * gradient[i];
                square[i] = 0.999 * square[i] + 0.001 * gradient[i] * gradient[i];
                double step = mean[i] / (1 - decay1) / (sqrt(square[i] / (1 - decay2)) + 1e-8);
                network->values[i] -= t->learning_rate * (step + t->weight_decay * network->values[i]);
            }
        }
        epoch_loss /= (double)n;
        if (!isfinite(epoch_loss)) status = NN_DIVERGED;
    }
    if (loss) *loss = epoch_loss;
    free(memory);
    free(order);
    return status;
}

nn_status nn_save(const nn_network *network, const char *path) {
    if (!network || !path) return NN_BAD_ARGUMENT;
    FILE *file = fopen(path, "w");
    if (!file) return NN_IO;
    fprintf(file, "nn 1\n%zu %d %d\n", network->count, (int)network->hidden, (int)network->loss);
    for (size_t l = 0; l < network->count; l++) fprintf(file, "%zu ", network->sizes[l]);
    fputc('\n', file);
    for (size_t i = 0; i < network->parameters; i++) fprintf(file, "%a\n", network->values[i]);
    int failed = ferror(file);
    return fclose(file) != 0 || failed ? NN_IO : NN_OK;
}

nn_status nn_load(nn_network **out, const char *path) {
    if (!out || !path) return NN_BAD_ARGUMENT;
    *out = NULL;
    FILE *file = fopen(path, "r");
    if (!file) return NN_IO;
    nn_status status = NN_BAD_FILE;
    nn_network *network = NULL;
    size_t count = 0, sizes[MAX_LAYERS];
    int hidden = 0, loss = 0;
    if (fscanf(file, "nn 1 %zu %d %d", &count, &hidden, &loss) != 3 || count < 2 || count > MAX_LAYERS || hidden < 0 || loss < 0) goto done;
    for (size_t l = 0; l < count; l++)
        if (fscanf(file, "%zu", &sizes[l]) != 1) goto done;
    status = nn_create(&network, sizes, count, (nn_activation)hidden, (nn_loss)loss, 0);
    if (status != NN_OK) {
        status = status == NN_BAD_ARGUMENT ? NN_BAD_FILE : status;
        goto done;
    }
    for (size_t i = 0; i < network->parameters; i++)
        if (fscanf(file, "%la", &network->values[i]) != 1) {
            nn_free(network);
            network = NULL;
            status = NN_BAD_FILE;
            goto done;
        }
    *out = network;
done:
    fclose(file);
    return status;
}

const char *nn_message(nn_status status) {
    switch (status) {
    case NN_OK: return "success";
    case NN_BAD_ARGUMENT: return "invalid argument";
    case NN_NO_MEMORY: return "out of memory";
    case NN_IO: return "the file could not be read or written";
    case NN_BAD_FILE: return "the file does not hold a network";
    case NN_DIVERGED: return "training diverged; lower the learning rate";
    }
    return "unknown status";
}
