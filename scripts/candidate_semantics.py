"""Pre-reviewed postimages and independent differential checks over pinned project revisions."""
from dataclasses import replace


def templates(case):
    """Generate finite alternatives from trusted literals, never by formatting model bytes."""
    path, = case.faults
    fault = case.faults[path]
    if fault.tag == "INDEX":
        # Only the two observed uses (declaration and validator) exist in this pinned parent.
        if case.seed()[path].count("_RE_ARRAY_INDEX") != 2:
            raise ValueError("index pattern acquired another consumer")
        old = "re.compile('0|[1-9][0-9]*$')"
        choices = [f"re.compile({raw}{q}{prefix}{group}0|[1-9][0-9]*){end}{q})"
                   for raw, end in [("r", "\\Z"), ("", "\\\\Z")]
                   for prefix in ("", "^") for group in ("(", "(?:") for q in ("'", '"')]
    else:
        old = fault.broken
        choices = {
            "MUTATION": ["v = new(big.Float).Neg(v)", "v = (&big.Float{}).Neg(v)"],
            "CLOCK": ["int((u + '0' * 6)[:6])", 'int((u + "0" * 6)[:6])',
                      "int((u[:6] + '000000')[:6])", 'int((u[:6] + "000000")[:6])'],
            "JOIN": ["self.__class__.from_parts(chain(self.parts,suffix_parts))",
                     "type(self).from_parts(chain(self.parts,suffix_parts))"],
        }[fault.tag]
    if case.seed()[path].count(old) != 1:
        raise ValueError("template must identify one location")
    return path, old, choices


def extra_images(case):
    path, old, choices = templates(case)
    source = case.seed()[path]
    return {path: [source.replace(old, new, 1) for new in choices]}


# Only our reviewed harness and the trusted upstream implementation enter the private comparator.
INDEX = r'''
import itertools, unittest, jsonpointer, upstream_reference

class Differential(unittest.TestCase):
    def test_array_parts(self):
        def observe(module, key):
            try:
                return module.JsonPointer.get_part([], key)
            except module.JsonPointerException:
                return "invalid"

        for length in range(5):
            for group in itertools.product("0129ax\n١", repeat=length):
                key = "".join(group)
                self.assertEqual(observe(jsonpointer, key), observe(upstream_reference, key), "PROBE_INDEX")
                self.assertEqual(jsonpointer.JsonPointer.get_part({key: 1}, key), key, "PROBE_INDEX")
'''

JOIN = r'''
import unittest, jsonpointer, upstream_reference

class Differential(unittest.TestCase):
    def test_subclass(self):
        def observe(module, prefix, suffix):
            class A(module.JsonPointer): pass
            class B(module.JsonPointer): pass
            source = A(prefix)
            result = []
            for arg in [B(suffix), suffix, B(suffix).parts]:
                for out in [source.join(arg), source / arg]:
                    result.append((type(out) is A, out.path, source.path))
            return result

        for prefix in ("", "/0", "/x~1y", "/a~0b/c"):
            for suffix in ("", "/1", "/x~1x", "/m~0n", "//"):
                self.assertEqual(observe(jsonpointer, prefix, suffix),
                                 observe(upstream_reference, prefix, suffix), "PROBE_JOIN")
'''

CLOCK = r'''
import parse, upstream_reference

def test_fractions():
    for n in range(1, 10):
        for seed in range(71):
            fraction = str((seed * 501902 + 1) % 10**n).zfill(n)
            stamp = "2024-02-29T20:10:30." + fraction + "Z"
            assert parse.parse("{:ti}", stamp)[0] == upstream_reference.parse("{:ti}", stamp)[0], "PROBE_CLOCK"
'''

MUTATION = r'''
package humanize_test

import (
    "testing"
    "math/big"
    "github.com/dustin/go-humanize"
)

func TestAgainstUpstream(t *testing.T) {
    for _, prec := range []uint{24, 53, 80, 192} {
        for _, mode := range []big.RoundingMode{big.ToNearestEven, big.ToZero, big.AwayFromZero} {
            for _, val := range []string{"-0.5", "-1234567.875", "-9007199254740993.25", "0", "19.25", "-Inf", "+Inf"} {
                x, _, err := big.ParseFloat(val, 10, prec, mode)
                if err != nil { t.Fatal(err) }
                saved := new(big.Float).Copy(x)
                want := historyReference(new(big.Float).Copy(x))
                if humanize.BigCommaf(x) != want || humanize.BigCommaf(x) != want ||
                    x.Cmp(saved) != 0 || x.Prec() != saved.Prec() || x.Mode() != saved.Mode() {
                    t.Fatal("PROBE_MUTATION")
                }
            }
        }
    }
}
'''


def differential(case):
    """Run after ranking only. The extra source files never enter a worker's worktree."""
    path, = case.faults
    tag = case.faults[path].tag
    vectors, test = {"INDEX": (4681, INDEX), "JOIN": (20, JOIN), "CLOCK": (639, CLOCK),
                     "MUTATION": (84, MUTATION)}[tag]
    source = case.originals[path]
    if tag == "MUTATION":
        source = source.replace("package humanize", "package humanize_test", 1)
        source = source.replace("func BigCommaf(", "func historyReference(", 1)
        filename = "upstream_reference_test.go"
    else:
        filename = "upstream_reference.py"
    return vectors, replace(case, private_test=test, regression=case.regression | {filename: source})
