/* A fully connected neural network, trained by backpropagation. No dependencies beyond the C library. */
#ifndef NN_H
#define NN_H

#include <stddef.h>
#include <stdint.h>

typedef enum { NN_TANH, NN_RELU, NN_SIGMOID, NN_LINEAR } nn_activation;

/* What the output layer means, and with it the loss: probabilities of classes, or plain numbers. */
typedef enum { NN_CROSS_ENTROPY, NN_SQUARED_ERROR } nn_loss;

typedef enum { NN_OK = 0, NN_BAD_ARGUMENT = -1, NN_NO_MEMORY = -2, NN_IO = -3, NN_BAD_FILE = -4, NN_DIVERGED = -5 } nn_status;

typedef struct nn_network nn_network;

typedef struct {
    double learning_rate;
    double weight_decay;
    size_t batch;
    size_t epochs;
    uint64_t seed; /* order of the examples */
} nn_training;

/* `sizes` holds the width of every layer from input to output; `count` is at least 2. */
nn_status nn_create(nn_network **out, const size_t *sizes, size_t count, nn_activation hidden, nn_loss loss, uint64_t seed);
void nn_free(nn_network *network);

size_t nn_inputs(const nn_network *network);
size_t nn_outputs(const nn_network *network);
size_t nn_parameter_count(const nn_network *network);
/* All weights and biases in one array, layer by layer. */
double *nn_parameters(nn_network *network);

/* Compute the output for one example. With NN_CROSS_ENTROPY the outputs are probabilities. */
nn_status nn_predict(nn_network *network, const double *input, double *output);

/* Mean loss over `n` examples. When `gradient` is not NULL it receives the derivative for every parameter. */
nn_status nn_evaluate(nn_network *network, const double *inputs, const double *targets, size_t n, double *loss, double *gradient);

/* Train with Adam. `loss`, when not NULL, receives the mean loss of the last epoch. */
nn_status nn_train(nn_network *network, const double *inputs, const double *targets, size_t n, const nn_training *training, double *loss);

/* Files are portable between machines: text, with every number written exactly. */
nn_status nn_save(const nn_network *network, const char *path);
nn_status nn_load(nn_network **out, const char *path);

const char *nn_message(nn_status status);

/* Uniform numbers in [0, 1), reproducible on every platform. */
double nn_random(uint64_t *state);

#endif
