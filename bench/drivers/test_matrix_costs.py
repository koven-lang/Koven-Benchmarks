"""Small independent checks for the formula and receipt comparison."""
import unittest

from matrix_costs import product, distances, CHECK_SIZES, PLB2
from matrix_compare import compare


class MatrixChecks(unittest.TestCase):
    def test_closed_form_agrees_with_direct_integer_products(self):
        for n in range(1, 25):
            expected = [sum((i*i-k*k)*(k*k-j*j) for k in range(n))/n**4
                        for i in range(n) for j in range(n)]
            self.assertEqual(list(product(n)), expected)

    def test_invalid_products_are_rejected(self):
        for value in (float("nan"), float("inf"), -float("inf"), 0.001):
            with self.assertRaises(ValueError):
                distances([0.0], [value])
        with self.assertRaises(ValueError):
            distances([0, 0], [0])

    def test_center_is_not_the_full_matrix(self):
        def receipt():
            return dict(plb2=PLB2,
                        hashes=dict.fromkeys(("original", "matched", "wrapper", "koven", "probe.c", "probe.ko"), "0"*64),
                        checks={str(n): {"center": "0", "elements": n*n, "reference": "a"*64,
                                         "tile-c": {"output": "a"*64},
                                         "tile-ko" if n <= 256 else "probe-ko": {"output": "b"*64}}
                                for n in CHECK_SIZES})
        a, b = receipt(), receipt()
        b["checks"]["768"]["probe-ko"]["output"] = "c"*64
        counts, cells = compare(a, b)
        self.assertEqual(counts["koven"], len(CHECK_SIZES)-1)
        self.assertEqual(cells, sum(n*n for n in CHECK_SIZES if n != 768))
        b["hashes"]["probe.c"] = "d"*64
        with self.assertRaises(ValueError):
            compare(a, b)


if __name__ == "__main__":
    unittest.main()
