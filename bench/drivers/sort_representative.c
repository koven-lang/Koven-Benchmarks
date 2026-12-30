#include <stdlib.h>
#include <stdio.h>
#include "text.h"

static int equal_keys(const void *left, const void *right) {
    (void)left;
    (void)right;
    return 0;
}

static int numeric(const void *left, const void *right) {
    double a = strtod(((const struct line *)left)->data, NULL);
    double b = strtod(((const struct line *)right)->data, NULL);
    return (a > b) - (a < b);
}

static int descending(const void *left, const void *right) {
    return -numeric(left, right);
}

int main(int argc, char **argv) {
    struct line rows[512];
    if (argc > 1) {
        if (argc < 4 || argc > 514) return 2;
        size_t n = (size_t)argc - 2;
        /* Keep the original index in the field ignored by numeric comparison. */
        for (size_t i = 0; i < n; ++i)
            rows[i] = (struct line){ argv[i+2], i };
        qsort(rows, n, sizeof(*rows), argv[1][0] == 'r' ? descending : numeric);
        for (size_t i = 0; i < n; ++i)
            if (!i || numeric(&rows[i-1], &rows[i]))
                printf("%zu\n", rows[i].len);
        return 0;
    }
    for (size_t size = 2; size <= 512; ++size) {
        for (size_t i = 0; i < size; ++i)
            rows[i] = (struct line){ NULL, i };
        qsort(rows, size, sizeof(*rows), equal_keys);
        printf("%zu %zu\n", size, rows[0].len);
    }
    return 0;
}
