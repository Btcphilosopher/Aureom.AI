#include "about.h"
#include <stdio.h>
#include <string.h>

int main(void) {
    if (strcmp(about(), "@{dist} 0.1.0") != 0) {
        fprintf(stderr, "%s:%d: unexpected about(): %s\n", __FILE__, __LINE__, about());
        return 1;
    }
    return 0;
}
