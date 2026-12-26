# @{title}

A fully connected neural network in C11, trained by backpropagation with the Adam optimiser. It needs nothing beyond the C library.

```bash
cmake -S c -B c/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build c/build
c/build/train spirals.nn      # learns to separate two spirals and saves the network
```

```c
#include "nn.h"

const size_t sizes[] = {2, 16, 2};
nn_network *network;
nn_status status = nn_create(&network, sizes, 3, NN_TANH, NN_CROSS_ENTROPY, 1 /* seed */);
if (status == NN_OK) status = nn_train(network, inputs, targets, n, &(nn_training){.learning_rate = 0.01, .batch = 32, .epochs = 100, .seed = 1}, NULL);
if (status == NN_OK) status = nn_predict(network, input, probabilities);
if (status != NN_OK) fprintf(stderr, "%s\n", nn_message(status));
nn_free(network);
```

The complete interface is in [`nn.h`](c/include/nn.h).

| Part | Choices |
|---|---|
| Hidden layers | tanh, ReLU, sigmoid or linear |
| Loss | Cross-entropy on class probabilities, or squared error on plain numbers |
| Files | Text; a loaded network answers bit for bit like the saved one |

## Test

```bash
ctest --test-dir c/build --output-on-failure
c/build/verify                # against exact least squares and finite differences
c/build/bench
```

The tests run under AddressSanitizer and UndefinedBehaviorSanitizer. The gradient test compares backpropagation with the definition of a derivative for every activation and loss.

## Limits

One thread, double precision, dense layers only. A network must not be used by two threads at once.
