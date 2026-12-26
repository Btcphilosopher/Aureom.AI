/* A saved network answers exactly as before; damaged files are refused. */
#include "check.h"
#include "nn.h"

static void write_file(const char *path, const char *text) {
    FILE *file = fopen(path, "w");
    CHECK(file != NULL);
    fputs(text, file);
    CHECK(fclose(file) == 0);
}

int main(void) {
    const char *path = "test_storage.nn";
    const size_t sizes[] = {4, 6, 3};
    const double input[4] = {0.1, -0.7, 1.3, 1e-3};
    double before[3], after[3];
    nn_network *network, *loaded;
    CHECK(nn_create(&network, sizes, 3, NN_RELU, NN_CROSS_ENTROPY, 9) == NN_OK);
    CHECK(nn_predict(network, input, before) == NN_OK);
    CHECK(nn_save(network, path) == NN_OK);
    nn_free(network);
    CHECK(nn_load(&loaded, path) == NN_OK);
    CHECK(nn_predict(loaded, input, after) == NN_OK);
    for (int i = 0; i < 3; i++) CHECK(before[i] == after[i]);
    nn_free(loaded);

    const char *damaged[] = {"", "nn 2\n2 0 0\n1 1\n", "nn 1\n2 0 0\n1 1\n0x1p+0\n", "nn 1\n99999 0 0\n", "nn 1\n2 0 0\n0 1\n", "nn 1\n2 9 0\n1 1\n1 1\n", "nn 1\n2 0 0\n1 99999999999\n"};
    for (size_t i = 0; i < sizeof damaged / sizeof *damaged; i++) {
        write_file(path, damaged[i]);
        CHECK(nn_load(&loaded, path) == NN_BAD_FILE);
        CHECK(loaded == NULL);
    }
    CHECK(remove(path) == 0);
    CHECK(nn_load(&loaded, path) == NN_IO);
    return 0;
}
