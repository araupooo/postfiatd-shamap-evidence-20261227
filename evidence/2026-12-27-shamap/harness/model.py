#!/usr/bin/env python3
"""Synthetic model of SHAMap branch/hash-order logic.

This harness is a stdlib-only Python model written from the pinned
postfiatd source anchors cited in ../REPORT.md. It does NOT execute,
link, or embed postfiatd code; it re-implements the documented rules
(radix-16 nibble branching, hash-prefix domain separation, inner-node
hash over 16 child slots in branch order with zero fill, compressed
inner wire form, node-ID masking, missing-node discovery, known-node
validation, proof-path verification, copy-on-write sharing) and checks
them against synthetic inputs. Passing here validates the model against
itself and the cited rules, not the upstream binary.

Output: JSON on stdout, human log on stderr. Deterministic: no clock,
no randomness, no environment input.
"""
import hashlib
import json
import sys

ZERO = bytes(32)
BRANCH = 16
LEAF_DEPTH = 64

# Hash prefixes: 4-byte big-endian, three ASCII bytes + zero byte
# (include/xrpl/protocol/HashPrefix.h:32-36,57,60,63,66).
PREFIX = {
    "transactionID": b"TXN\x00",
    "txNode": b"SND\x00",
    "leafNode": b"MLN\x00",
    "innerNode": b"MIN\x00",
}
# Wire type bytes (src/xrpld/shamap/SHAMapTreeNode.h:38-42).
WIRE = {"tx": 0, "account_state": 1, "inner": 2, "compressed_inner": 3,
        "tx_meta": 4}


def sha512_half(*parts):
    h = hashlib.sha512()
    for p in parts:
        h.update(p)
    return h.digest()[:32]


def nibble(key, depth):
    """selectBranch: high nibble on even depth, low on odd
    (detail/SHAMapNodeID.cpp:138-159)."""
    b = key[depth // 2]
    return (b >> 4) if depth % 2 == 0 else (b & 0xF)


def depth_mask(depth):
    """Mask keeping the first `depth` nibbles (SHAMapNodeID.cpp:31-56)."""
    out = bytearray(32)
    for i in range(depth):
        if i % 2 == 0:
            out[i // 2] |= 0xF0
        else:
            out[i // 2] |= 0xFF
    return bytes(out)


def node_id(depth, key):
    """createID masks the key; out-of-range depth clamps to leafDepth
    (SHAMapNodeID.cpp:161-173)."""
    if depth < 0 or depth > LEAF_DEPTH:
        depth = LEAF_DEPTH
    m = depth_mask(depth)
    return depth, bytes(a & b for a, b in zip(key, m))


def deserialize_node_id(raw):
    """33-byte wire form; reject wrong size, depth > 64, unmasked id
    (SHAMapNodeID.cpp:118-136)."""
    if len(raw) != 33:
        return None
    depth = raw[32]
    if depth > LEAF_DEPTH:
        return None
    ident = raw[:32]
    m = depth_mask(depth)
    if ident != bytes(a & b for a, b in zip(ident, m)):
        return None
    return depth, ident


class Leaf:
    def __init__(self, key, data, kind="account_state", cowid=1):
        self.key, self.data, self.kind, self.cowid = key, data, kind, cowid

    def hash(self):
        if self.kind == "account_state":
            return sha512_half(PREFIX["leafNode"], self.data, self.key)
        if self.kind == "tx":
            return sha512_half(PREFIX["transactionID"], self.data)
        if self.kind == "tx_meta":
            return sha512_half(PREFIX["txNode"], self.data, self.key)
        raise ValueError(self.kind)


class Inner:
    def __init__(self, cowid=1):
        self.children = {}  # branch -> Leaf|Inner
        self.cowid = cowid
        self.full_below_gen = 0

    @property
    def is_branch(self):
        bits = 0
        for b in self.children:
            bits |= 1 << b
        return bits

    def branch_count(self):
        return bin(self.is_branch).count("1")

    def child_hashes(self):
        """All 16 slots in branch order, zero for empty
        (detail/TaggedPointer.ipp:177-202)."""
        return [self.children[b].hash() if b in self.children else ZERO
                for b in range(BRANCH)]

    def hash(self):
        """Empty inner hashes to zero; otherwise prefix + 16 slots
        (detail/SHAMapInnerNode.cpp:202-215)."""
        if not self.children:
            return ZERO
        return sha512_half(PREFIX["innerNode"], *self.child_hashes())

    def serialize_wire(self):
        """Compressed form below 12 branches, full form otherwise
        (detail/SHAMapInnerNode.cpp:232-255)."""
        if self.branch_count() < 12:
            out = bytearray()
            for b in sorted(self.children):
                out += self.children[b].hash()
                out.append(b)
            out.append(WIRE["compressed_inner"])
            return bytes(out)
        out = bytearray()
        for h in self.child_hashes():
            out += h
        out.append(WIRE["inner"])
        return bytes(out)


def parse_compressed_inner(raw):
    """Entries are (32-byte hash, 1-byte position); position >= 16 is
    invalid (detail/SHAMapInnerNode.cpp:166-200)."""
    if not raw or raw[-1] != WIRE["compressed_inner"]:
        raise ValueError("not compressed inner")
    body = raw[:-1]
    if len(body) % 33 != 0:
        raise ValueError("truncated entry")
    slots = {}
    for i in range(0, len(body), 33):
        h, pos = body[i:i + 32], body[i + 32]
        if pos >= BRANCH:
            raise ValueError("invalid CI node")
        if h != ZERO:
            slots[pos] = h
    return slots


class Tree:
    """Radix-16 trie; a leaf sits at the shallowest depth where its
    branch is uncontested, inner nodes split on collision."""

    def __init__(self):
        self.root = Inner()

    def _insert(self, node, leaf, depth):
        b = nibble(leaf.key, depth)
        cur = node.children.get(b)
        if cur is None:
            node.children[b] = leaf
        elif isinstance(cur, Leaf):
            if cur.key == leaf.key:
                node.children[b] = leaf
            else:
                inner = Inner()
                node.children[b] = inner
                self._insert(inner, cur, depth + 1)
                self._insert(inner, leaf, depth + 1)
        else:
            self._insert(cur, leaf, depth + 1)

    def put(self, key, data, kind="account_state"):
        self._insert(self.root, Leaf(key, data, kind), 0)

    def get(self, key):
        node, depth = self.root, 0
        while True:
            cur = node.children.get(nibble(key, depth))
            if cur is None:
                return None
            if isinstance(cur, Leaf):
                return cur if cur.key == key else None
            node, depth = cur, depth + 1

    def delete(self, key):
        def rec(node, depth):
            b = nibble(key, depth)
            cur = node.children.get(b)
            if cur is None:
                return False
            if isinstance(cur, Leaf):
                if cur.key != key:
                    return False
                del node.children[b]
                return True
            if rec(cur, depth + 1):
                if not cur.children:
                    del node.children[b]
                elif len(cur.children) == 1:
                    only = next(iter(cur.children.values()))
                    if isinstance(only, Leaf):
                        node.children[b] = only
                return True
            return False
        return rec(self.root, 0)

    def root_hash(self):
        return self.root.hash()

    def leaves(self):
        out = []
        def rec(node):
            for b in sorted(node.children):
                c = node.children[b]
                if isinstance(c, Leaf):
                    out.append(c)
                else:
                    rec(c)
        rec(self.root)
        return out

    def proof_path(self, key):
        """Leaf-first list of (kind, payload) from leaf to root, as in
        getProofPath (detail/SHAMapSync.cpp:827-861)."""
        stack, node, depth = [], self.root, 0
        while True:
            stack.append(node)
            cur = node.children.get(nibble(key, depth))
            if cur is None:
                return []
            if isinstance(cur, Leaf):
                if cur.key != key:
                    return []
                stack.append(cur)
                break
            node, depth = cur, depth + 1
        return list(reversed(stack))


def verify_proof(root_hash, key, path):
    """Mirror verifyProofPath: empty or >65 entries fail; each node
    hash must match the expected hash walking root-to-leaf
    (detail/SHAMapSync.cpp:863-906)."""
    if not path or len(path) > 65:
        return False
    expected = root_hash
    nodes = list(reversed(path))  # root first
    for depth, node in enumerate(nodes):
        if node.hash() != expected:
            return False
        if isinstance(node, Inner):
            b = nibble(key, depth)
            expected = node.child_hashes()[b]
            if expected == ZERO:
                return False
        else:
            return depth + 1 == len(nodes) and node.key == key
    return False


def missing_nodes(tree, known_hashes, max_nodes, generation=1):
    """Collect child hashes not in known_hashes, capped at max_nodes;
    a full-below subtree is pruned (detail/SHAMapSync.cpp:319-433,
    SHAMapInnerNode.h:214-222)."""
    missing = []
    def rec(node):
        if node.full_below_gen == generation:
            return
        for b in sorted(node.children):
            if len(missing) >= max_nodes:
                return
            child = node.children[b]
            if child.hash() not in known_hashes:
                missing.append(child.hash())
            elif isinstance(child, Inner):
                rec(child)
    rec(tree.root)
    return missing


def add_known_node(child_hash, candidate, target_depth, target_id,
                   branch_empty, synching=True):
    """Validation order of addKnownNode (detail/SHAMapSync.cpp:580-701):
    not synching -> duplicate; empty branch -> invalid; hash mismatch
    -> invalid; leaf position mismatch -> invalid; else useful."""
    if not synching:
        return "duplicate"
    if branch_empty:
        return "invalid"
    if candidate.hash() != child_hash:
        return "invalid"
    if isinstance(candidate, Leaf):
        if node_id(target_depth, candidate.key)[1] != target_id:
            return "invalid"
    return "useful"


def fetch(hash_, cache, db, filter_=None, throw=False):
    """fetchNodeNT order cache -> DB -> sync filter; fetchNode throws
    on missing (detail/SHAMap.cpp:250-293)."""
    for store in (cache, db, filter_):
        if store and hash_ in store:
            return store[hash_]
    if throw:
        raise KeyError("Missing Node: " + hash_.hex())
    return None


def key(n):
    return hashlib.sha256(b"key-%d" % n).digest()


CASES = []


def case(name):
    def deco(fn):
        CASES.append((name, fn))
        return fn
    return deco


@case("nibble-even-depth-high")
def _():
    return nibble(bytes([0xAB]) + ZERO[:31], 0) == 0xA


@case("nibble-odd-depth-low")
def _():
    return nibble(bytes([0xAB]) + ZERO[:31], 1) == 0xB



@case("nibble-range-0-15")
def _():
    return all(0 <= nibble(key(i), d) < 16
               for i in range(20) for d in range(64))



@case("depth-mask-one-nibble")
def _():
    return depth_mask(1) == bytes([0xF0]) + ZERO[:31]


@case("depth-mask-full")
def _():
    return depth_mask(64) == bytes([0xFF] * 32)


@case("node-id-masks-key")
def _():
    d, ident = node_id(3, bytes([0xAB, 0xCD]) + ZERO[:30])
    return d == 3 and ident[:2] == bytes([0xAB, 0xC0])


@case("node-id-depth-clamp-high")
def _():
    d, _ = node_id(200, key(1))
    return d == 64



@case("deserialize-node-id-ok")
def _():
    d, ident = node_id(5, key(2))
    return deserialize_node_id(ident + bytes([d])) == (d, ident)


@case("deserialize-node-id-wrong-size")
def _():
    return deserialize_node_id(b"\x00" * 32) is None


@case("deserialize-node-id-depth-too-big")
def _():
    return deserialize_node_id(ZERO + bytes([65])) is None


@case("deserialize-node-id-unmasked")
def _():
    raw = bytes([0xFF]) + ZERO[:31] + bytes([1])
    return deserialize_node_id(raw) is None


@case("prefix-domain-separation")
def _():
    data = b"same-bytes-here!"
    hs = {sha512_half(p, data) for p in PREFIX.values()}
    return len(hs) == 4



@case("account-state-leaf-hash-includes-key")
def _():
    a = Leaf(key(1), b"data-data-data", "account_state")
    b = Leaf(key(2), b"data-data-data", "account_state")
    return a.hash() != b.hash()


@case("tx-leaf-hash-excludes-key")
def _():
    a = Leaf(key(1), b"data-data-data", "tx")
    b = Leaf(key(2), b"data-data-data", "tx")
    return a.hash() == b.hash()


@case("tx-meta-leaf-hash-includes-key")
def _():
    a = Leaf(key(1), b"data-data-data", "tx_meta")
    b = Leaf(key(2), b"data-data-data", "tx_meta")
    return a.hash() != b.hash()


@case("leaf-kind-separation")
def _():
    hs = {Leaf(key(1), b"data-data-data", k).hash()
          for k in ("account_state", "tx", "tx_meta")}
    return len(hs) == 3


@case("empty-inner-hash-zero")
def _():
    return Inner().hash() == ZERO


@case("inner-hash-branch-order-matters")
def _():
    a, b = Inner(), Inner()
    leaf = Leaf(key(1), b"data-data-data")
    a.children[3] = leaf
    b.children[4] = leaf
    return a.hash() != b.hash()


@case("inner-hash-zero-fill-equivalence")
def _():
    inner = Inner()
    inner.children[0] = Leaf(key(1), b"data-data-data")
    manual = sha512_half(PREFIX["innerNode"], inner.children[0].hash(),
                         *([ZERO] * 15))
    return inner.hash() == manual


@case("is-branch-bitmask")
def _():
    inner = Inner()
    for b in (0, 5, 15):
        inner.children[b] = Leaf(key(b), b"data-data-data")
    return inner.is_branch == (1 | (1 << 5) | (1 << 15))


@case("branch-count-popcount")
def _():
    inner = Inner()
    for b in (1, 2, 3, 9):
        inner.children[b] = Leaf(key(b), b"data-data-data")
    return inner.branch_count() == 4


@case("compressed-wire-below-12")
def _():
    inner = Inner()
    for b in range(11):
        inner.children[b] = Leaf(key(b), b"data-data-data")
    return inner.serialize_wire()[-1] == WIRE["compressed_inner"]


@case("full-wire-at-12")
def _():
    inner = Inner()
    for b in range(12):
        inner.children[b] = Leaf(key(b), b"data-data-data")
    raw = inner.serialize_wire()
    return raw[-1] == WIRE["inner"] and len(raw) == 16 * 32 + 1


@case("compressed-wire-roundtrip")
def _():
    inner = Inner()
    for b in (2, 7, 14):
        inner.children[b] = Leaf(key(b), b"data-data-data")
    slots = parse_compressed_inner(inner.serialize_wire())
    return slots == {b: inner.children[b].hash() for b in (2, 7, 14)}


@case("compressed-wire-bad-position")
def _():
    raw = ZERO + bytes([16, WIRE["compressed_inner"]])
    try:
        parse_compressed_inner(raw)
        return False
    except ValueError:
        return True



@case("empty-tree-root-zero")
def _():
    return Tree().root_hash() == ZERO


@case("single-leaf-root-nonzero")
def _():
    t = Tree()
    t.put(key(1), b"data-data-data")
    return t.root_hash() != ZERO and t.get(key(1)) is not None


@case("insert-order-independence")
def _():
    a, b = Tree(), Tree()
    for i in range(30):
        a.put(key(i), b"value-%d-pad" % i)
    for i in reversed(range(30)):
        b.put(key(i), b"value-%d-pad" % i)
    return a.root_hash() == b.root_hash()


@case("update-changes-root")
def _():
    t = Tree()
    t.put(key(1), b"data-data-data")
    before = t.root_hash()
    t.put(key(1), b"other-data-pad!")
    return t.root_hash() != before and len(t.leaves()) == 1


@case("delete-restores-root")
def _():
    t = Tree()
    for i in range(10):
        t.put(key(i), b"value-%d-pad" % i)
    before = t.root_hash()
    t.put(key(99), b"extra-data-pad")
    t.delete(key(99))
    return t.root_hash() == before


@case("delete-missing-noop")
def _():
    t = Tree()
    t.put(key(1), b"data-data-data")
    before = t.root_hash()
    return t.delete(key(2)) is False and t.root_hash() == before


@case("shared-prefix-deep-split")
def _():
    base = bytearray(key(7))
    k1 = bytes(base)
    base[31] ^= 0x01
    k2 = bytes(base)
    t = Tree()
    t.put(k1, b"data-data-data")
    t.put(k2, b"data-data-data")
    return (t.get(k1) is not None and t.get(k2) is not None
            and len(t.leaves()) == 2)



@case("leaves-sorted-by-key")
def _():
    t = Tree()
    for i in range(25):
        t.put(key(i), b"value-%d-pad" % i)
    ks = [leaf.key for leaf in t.leaves()]
    return ks == sorted(ks)


@case("proof-path-verifies")
def _():
    t = Tree()
    for i in range(20):
        t.put(key(i), b"value-%d-pad" % i)
    return verify_proof(t.root_hash(), key(5), t.proof_path(key(5)))


@case("proof-path-wrong-root")
def _():
    t = Tree()
    for i in range(20):
        t.put(key(i), b"value-%d-pad" % i)
    return not verify_proof(key(123), key(5), t.proof_path(key(5)))


@case("proof-path-tampered-leaf")
def _():
    t = Tree()
    for i in range(20):
        t.put(key(i), b"value-%d-pad" % i)
    path = t.proof_path(key(5))
    path[0] = Leaf(key(5), b"tampered-data!")
    return not verify_proof(t.root_hash(), key(5), path)


@case("proof-path-empty-fails")
def _():
    return not verify_proof(key(1), key(1), [])


@case("proof-path-too-long-fails")
def _():
    return not verify_proof(key(1), key(1), [Inner()] * 66)



@case("missing-nodes-all-unknown")
def _():
    t = Tree()
    for i in range(8):
        t.put(key(i), b"value-%d-pad" % i)
    got = missing_nodes(t, set(), 100)
    return len(got) == t.root.branch_count()


@case("missing-nodes-cap")
def _():
    t = Tree()
    for i in range(40):
        t.put(key(i), b"value-%d-pad" % i)
    return len(missing_nodes(t, set(), 3)) == 3


@case("missing-nodes-none-when-known")
def _():
    t = Tree()
    for i in range(8):
        t.put(key(i), b"value-%d-pad" % i)
    known = set()
    def collect(node):
        for c in node.children.values():
            known.add(c.hash())
            if isinstance(c, Inner):
                collect(c)
    collect(t.root)
    return missing_nodes(t, known, 100) == []


@case("missing-nodes-full-below-prunes")
def _():
    t = Tree()
    for i in range(8):
        t.put(key(i), b"value-%d-pad" % i)
    t.root.full_below_gen = 1
    return missing_nodes(t, set(), 100, generation=1) == []


@case("missing-nodes-stale-generation")
def _():
    t = Tree()
    for i in range(8):
        t.put(key(i), b"value-%d-pad" % i)
    t.root.full_below_gen = 1
    return len(missing_nodes(t, set(), 100, generation=2)) > 0


@case("add-known-node-useful")
def _():
    leaf = Leaf(key(1), b"data-data-data")
    target = node_id(1, key(1))[1]
    return add_known_node(leaf.hash(), leaf, 1, target, False) == "useful"


@case("add-known-node-hash-mismatch")
def _():
    leaf = Leaf(key(1), b"data-data-data")
    target = node_id(1, key(1))[1]
    return add_known_node(key(9), leaf, 1, target, False) == "invalid"


@case("add-known-node-empty-branch")
def _():
    leaf = Leaf(key(1), b"data-data-data")
    target = node_id(1, key(1))[1]
    return add_known_node(leaf.hash(), leaf, 1, target, True) == "invalid"


@case("add-known-node-leaf-position-mismatch")
def _():
    leaf = Leaf(key(1), b"data-data-data")
    wrong_target = node_id(1, key(2))[1]
    if wrong_target == node_id(1, key(1))[1]:
        wrong_target = node_id(2, key(2))[1]
        return add_known_node(leaf.hash(), leaf, 2,
                              wrong_target, False) == "invalid"
    return add_known_node(leaf.hash(), leaf, 1,
                          wrong_target, False) == "invalid"


@case("add-known-node-not-synching-duplicate")
def _():
    leaf = Leaf(key(1), b"data-data-data")
    target = node_id(1, key(1))[1]
    return add_known_node(leaf.hash(), leaf, 1, target, False,
                          synching=False) == "duplicate"


@case("fetch-cache-before-db")
def _():
    h = key(1)
    return fetch(h, {h: "cache"}, {h: "db"}) == "cache"


@case("fetch-db-before-filter")
def _():
    h = key(1)
    return fetch(h, {}, {h: "db"}, {h: "filter"}) == "db"



@case("fetch-missing-nt-none")
def _():
    return fetch(key(1), {}, {}) is None


@case("fetch-missing-throws")
def _():
    try:
        fetch(key(1), {}, {}, throw=True)
        return False
    except KeyError:
        return True


@case("cow-shared-node-unchanged")
def _():
    shared = Inner()
    shared.cowid = 0  # shareable: owned by no map
    shared.children[1] = Leaf(key(1), b"data-data-data")
    before = shared.hash()
    clone = Inner(cowid=2)
    clone.children = dict(shared.children)
    clone.children[2] = Leaf(key(2), b"data-data-data")
    return shared.hash() == before and clone.hash() != before


@case("delta-detects-difference")
def _():
    a, b = Tree(), Tree()
    for i in range(10):
        a.put(key(i), b"value-%d-pad" % i)
        b.put(key(i), b"value-%d-pad" % i)
    b.put(key(3), b"changed-value!")
    diff = {leaf.key for leaf in a.leaves()
            if b.get(leaf.key).data != leaf.data}
    return diff == {key(3)} and a.root_hash() != b.root_hash()


@case("invariant-inner-hash-iff-nonempty")
def _():
    t = Tree()
    for i in range(15):
        t.put(key(i), b"value-%d-pad" % i)
    def rec(node):
        if (node.hash() == ZERO) != (len(node.children) == 0):
            return False
        return all(rec(c) for c in node.children.values()
                   if isinstance(c, Inner))
    return rec(t.root)


@case("invariant-leaf-hash-nonzero")
def _():
    t = Tree()
    for i in range(15):
        t.put(key(i), b"value-%d-pad" % i)
    return all(leaf.hash() != ZERO for leaf in t.leaves())


def main():
    results = []
    for name, fn in CASES:
        try:
            ok = bool(fn())
            detail = "ok" if ok else "assertion false"
        except Exception as exc:  # model bug counts as failure, not crash
            ok, detail = False, "%s: %s" % (type(exc).__name__, exc)
        results.append({"name": name, "pass": ok, "detail": detail})
        print("%s %s" % ("PASS" if ok else "FAIL", name), file=sys.stderr)
    passed = sum(1 for r in results if r["pass"])
    canonical = json.dumps(results, sort_keys=True,
                           separators=(",", ":")).encode()
    digest = hashlib.sha256(canonical).hexdigest()
    out = {
        "model": "synthetic SHAMap branch/hash-order model; "
                 "does not execute postfiatd",
        "passed": passed,
        "total": len(results),
        "overall_pass": passed == len(results),
        "digest": digest,
        "results": results,
    }
    print(json.dumps(out, indent=2, sort_keys=True))
    print("HARNESS %s: %d/%d cases passed"
          % ("PASS" if out["overall_pass"] else "FAIL",
             passed, len(results)), file=sys.stderr)
    print("digest: %s" % digest, file=sys.stderr)
    return 0 if out["overall_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
