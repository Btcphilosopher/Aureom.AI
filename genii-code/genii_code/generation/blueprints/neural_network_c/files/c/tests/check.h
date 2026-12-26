#ifndef CHECK_H
#define CHECK_H

#include <math.h>
#include <stdio.h>
#include <stdlib.h>

#define CHECK(condition)                                                                 \
    do {                                                                                 \
        if (!(condition)) {                                                              \
            fprintf(stderr, "%s:%d: failed: %s\n", __FILE__, __LINE__, #condition);      \
            exit(1);                                                                     \
        }                                                                                \
    } while (0)

#define CHECK_NEAR(a, b, tolerance)                                                                                \
    do {                                                                                                           \
        double left = (a), right = (b);                                                                            \
        if (!(fabs(left - right) <= (tolerance))) {                                                                \
            fprintf(stderr, "%s:%d: failed: %s = %.12g, expected %.12g\n", __FILE__, __LINE__, #a, left, right);   \
            exit(1);                                                                                               \
        }                                                                                                          \
    } while (0)

#endif
