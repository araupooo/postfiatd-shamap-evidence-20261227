# SHAMap ledger state tree: node types, hashing, sync, missing nodes, invariants

Pinned upstream: postfiatd commit `0085a1ff885d6a446369cf73a4430f75af22be55`.
Every source claim below cites `path:line` in that pinned tree, verified by
`grep -n` against a read-only text copy. No upstream code was executed.
The accompanying harness (`harness/model.py`) is a synthetic stdlib model of
the branch/hash-order rules; it does not execute postfiatd.

## 1. Shape of the tree

- SHAMap is a radix-16 trie over 256-bit keys: each inner node has 16
  children (`src/xrpld/shamap/SHAMapInnerNode.h:39-40`), and the maximum
  leaf depth is 64 nibbles (`src/xrpld/shamap/SHAMap.h:119-123`).
- Branch selection consumes one nibble per level: the high nibble of byte
  `depth/2` on even depths, the low nibble on odd depths
  (`src/xrpld/shamap/detail/SHAMapNodeID.cpp:138-159`).
- A map is one of three kinds: transaction tree, state tree, or free tree
  (`src/xrpld/shamap/SHAMapMissingNode.h:34-38`).
- Occupancy is a 16-bit mask `isBranch_`
  (`src/xrpld/shamap/SHAMapInnerNode.h:50`); a branch is empty when its bit
  is clear (`src/xrpld/shamap/SHAMapInnerNode.h:202-204`) and the branch
  count is the mask popcount (`src/xrpld/shamap/SHAMapInnerNode.h:208-210`).
- Nodes are shared between map instances under copy-on-write: `cowid_ == 0`
  means not dirty, shareable, and eligible to appear in several maps; a node
  that must change is copied first and the copy marked unshareable
  (`src/xrpld/shamap/SHAMapTreeNode.h:56-62`,
  `src/xrpld/shamap/SHAMapTreeNode.h:94-102`). Mutating entry points assert a
  nonzero cowid (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:289`,
  `src/xrpld/shamap/detail/SHAMapLeafNode.cpp:57`).

## 2. Node types and wire encoding

- In-memory node types are `tnINNER=1`, `tnTRANSACTION_NM=2`,
  `tnTRANSACTION_MD=3`, `tnACCOUNT_STATE=4`
  (`src/xrpld/shamap/SHAMapTreeNode.h:44-49`).
- Wire type bytes are a separate numbering and must not be changed
  arbitrarily: transaction 0, account state 1, inner 2, compressed inner 3,
  transaction-with-meta 4 (`src/xrpld/shamap/SHAMapTreeNode.h:36-42`).
- Wire parsing dispatches on the trailing type byte in `makeFromWire`
  (`src/xrpld/shamap/detail/SHAMapTreeNode.cpp:114`); the storage form is
  parsed by `makeFromPrefix`
  (`src/xrpld/shamap/detail/SHAMapTreeNode.cpp:146`), keyed by hash prefix
  instead of a trailing byte.
- Inner nodes serialize compressed (only non-empty branches, as
  hash+position pairs) below 12 branches, and as all 16 hashes at 12 or
  more (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:232-255`). A compressed
  entry with position >= 16 is rejected as an invalid CI node
  (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:185-188`), and zero hashes in
  compressed entries do not set branch bits
  (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:190-193`).
- Leaf items have a minimum size of 12 bytes, asserted at construction
  (`src/xrpld/shamap/detail/SHAMapLeafNode.cpp:29-32`).

## 3. Hashing

- All node hashes are SHA-512 truncated to its first 32 bytes
  (`sha512Half`, `include/xrpl/protocol/digest.h:223-229`), domain-separated
  by a 4-byte prefix of three ASCII bytes plus a zero byte
  (`include/xrpl/protocol/HashPrefix.h:32-36`). The prefixes are protocol
  constants; changing one breaks compatibility
  (`include/xrpl/protocol/HashPrefix.h:44-55`).
- Prefix assignments: transaction ID `TXN`
  (`include/xrpl/protocol/HashPrefix.h:57`), transaction-plus-meta `SND`
  (`include/xrpl/protocol/HashPrefix.h:60`), account-state leaf `MLN`
  (`include/xrpl/protocol/HashPrefix.h:63`), inner node `MIN`
  (`include/xrpl/protocol/HashPrefix.h:66`).
- Account-state leaf hash covers prefix, item bytes, and key
  (`src/xrpld/shamap/SHAMapAccountStateLeafNode.h:68-72`).
  Transaction-plus-meta leaf hash likewise covers prefix, item, and key
  (`src/xrpld/shamap/SHAMapTxPlusMetaLeafNode.h:68-72`). A plain transaction
  leaf hash covers prefix and item only, without the key, because the hash
  itself is the transaction ID (`src/xrpld/shamap/SHAMapTxLeafNode.h:66-70`).
- Inner hash covers the `MIN` prefix followed by all 16 child hashes in
  branch order (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:202-215`).
  Iteration always yields 16 slots, substituting a zero hash for empty
  branches in the sparse representation
  (`src/xrpld/shamap/detail/TaggedPointer.ipp:177-202`), so sparse and dense
  storage of the same logical node hash identically.
- An inner node with no branches hashes to zero rather than to a hash of
  sixteen zero slots (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:204-213`).
- `updateHashDeep` refreshes stored child hashes from live child pointers
  before recomputing the inner hash
  (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:217-230`); the storage
  serialization writes the prefix plus the same 16 slots
  (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:257-268`), so the stored
  bytes are exactly the hash preimage after the prefix.

## 4. Node IDs

- A node ID is a depth plus the key masked to that many nibbles; the mask
  table has 65 entries, one per depth 0..64
  (`src/xrpld/shamap/detail/SHAMapNodeID.cpp:31-56`).
- Construction clamps a depth past 64 instead of throwing, because node IDs
  are built from peer-supplied depths on the ledger data path
  (`src/xrpld/shamap/detail/SHAMapNodeID.cpp:59-76`); `createID` applies the
  same clamp before indexing the mask table
  (`src/xrpld/shamap/detail/SHAMapNodeID.cpp:161-173`).
- The wire form is 33 bytes (32-byte ID, 1-byte depth); deserialization
  rejects other sizes, depths above 64, and IDs that are not already masked
  to their depth (`src/xrpld/shamap/detail/SHAMapNodeID.cpp:118-136`).
- A child ID sets the nibble at the parent depth and throws at leaf depth,
  where leaves have no children
  (`src/xrpld/shamap/detail/SHAMapNodeID.cpp:87-116`). `selectBranch` clamps
  a depth-64 query to 63 so a wrong branch is the worst outcome rather than
  an out-of-bounds read (`src/xrpld/shamap/detail/SHAMapNodeID.cpp:145-148`).

## 5. Fetch and missing nodes

- `fetchNodeNT` (no-throw) resolves a hash through cache, then the node
  database if the map is backed, then an optional sync filter
  (`src/xrpld/shamap/detail/SHAMap.cpp:250-271`). `fetchNode` throws
  `SHAMapMissingNode` when that returns nothing
  (`src/xrpld/shamap/detail/SHAMap.cpp:284-293`); the exception carries the
  map type and the missing hash or ID
  (`src/xrpld/shamap/SHAMapMissingNode.h:57-71`).
- Descending into a non-empty branch whose child cannot be fetched also
  throws, naming the child hash
  (`src/xrpld/shamap/detail/SHAMap.cpp:296-315`); descending into an empty
  branch is not an error.
- A database miss on a map believed complete flips it to incomplete and
  requests acquisition of the missing node by ledger sequence
  (`src/xrpld/shamap/detail/SHAMap.cpp:187-195`). Fetched nodes are
  canonicalized into the shared tree-node cache
  (`src/xrpld/shamap/detail/SHAMap.cpp:197-202`).
- `getMissingNodes(max, filter)` requires a nonzero root hash and a positive
  cap (`src/xrpld/shamap/detail/SHAMapSync.cpp:322-324`), runs at most 512
  async reads per pass (`src/xrpld/shamap/detail/SHAMapSync.cpp:329`), and
  returns immediately, clearing the synching flag, when the root is already
  full-below the current cache generation
  (`src/xrpld/shamap/detail/SHAMapSync.cpp:333-341`). Full-below is a
  generation equality check on the inner node
  (`src/xrpld/shamap/SHAMapInnerNode.h:214-222`).
- Traversal starts at a random first child so concurrent threads produce
  different request sets (`src/xrpld/shamap/detail/SHAMapSync.cpp:343-355`),
  stops as soon as the cap is exhausted
  (`src/xrpld/shamap/detail/SHAMapSync.cpp:363-364`), and clears the synching
  flag when a full pass finds nothing missing
  (`src/xrpld/shamap/detail/SHAMapSync.cpp:428-430`).

## 6. Accepting nodes from peers

- `addKnownNode` returns `duplicate` immediately when the map is not
  synching (`src/xrpld/shamap/detail/SHAMapSync.cpp:588-592`) and `invalid`
  when the walked branch is empty, i.e. the node cannot belong to this tree
  (`src/xrpld/shamap/detail/SHAMapSync.cpp:605-609`).
- A received node whose recomputed hash differs from the expected child hash
  is rejected as corrupt (`src/xrpld/shamap/detail/SHAMapSync.cpp:626-630`).
- Hash validation alone is not sufficient for leaves: the leaf key must also
  mask to the target node ID at the target depth, otherwise the node is
  rejected for position mismatch
  (`src/xrpld/shamap/detail/SHAMapSync.cpp:632-654`). This blocks a valid
  leaf from being grafted at a wrong position.
- An inner node arriving at depth 64, or any node past it, marks the whole
  map `Invalid` (`src/xrpld/shamap/detail/SHAMapSync.cpp:656-667`); leaves
  may legitimately sit at any depth up to and including 64
  (`src/xrpld/shamap/detail/SHAMapSync.cpp:656-659`).
- Accepted nodes are canonicalized and reported to the sync filter with
  their prefixed serialization
  (`src/xrpld/shamap/detail/SHAMapSync.cpp:679-695`).

## 7. Proof paths and delta

- `getProofPath(key)` walks toward the key and returns the wire
  serializations leaf-first, or empty when no leaf with that exact key is
  on the path (`src/xrpld/shamap/detail/SHAMapSync.cpp:827-861`).
- `verifyProofPath` rejects empty paths and paths longer than 65 nodes,
  recomputes each node's hash root-to-leaf against the expected hash, and
  descends by `selectBranch` at each inner node; any parse exception from
  network-supplied blobs yields false, not a throw
  (`src/xrpld/shamap/detail/SHAMapSync.cpp:863-906`).
- Tree comparison for deltas is `SHAMap::compare(other, differences,
  maxCount)` (`src/xrpld/shamap/detail/SHAMapDelta.cpp:126`), capped by
  `maxCount` and treating a missing node during comparison as unreachable
  (`src/xrpld/shamap/detail/SHAMapDelta.cpp:153`).

## 8. Invariants

- Map level: root exists and is not a leaf, after forcing hash updates and
  walking every leaf (`src/xrpld/shamap/detail/SHAMap.cpp:1249-1261`).
- Inner node: every stored branch hash is nonzero and consistent with the
  `isBranch_` bit in both directions
  (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:438-470`); a non-root inner
  node has nonzero hash and at least one child
  (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:472-480`); hash is zero
  exactly when the child count is zero
  (`src/xrpld/shamap/detail/SHAMapInnerNode.cpp:481-483`).
- Leaf: hash nonzero and item non-null
  (`src/xrpld/shamap/detail/SHAMapLeafNode.cpp:92-98`).

## 9. Model coverage and limits

`harness/model.py` re-implements, in stdlib Python: nibble branch selection,
depth masking and node-ID clamping/deserialization rejection, prefix domain
separation, the three leaf hash forms, inner hashing over 16 ordered slots
with zero fill, the compressed/full wire threshold at 12 branches and
compressed-position rejection, radix insertion with leaf splitting,
insertion-order independence of the root hash, update/delete root behaviour,
proof-path verification including tamper and length rejection, missing-node
discovery with cap and full-below pruning, `addKnownNode` validation order,
fetch resolution order with throw/no-throw variants, copy-on-write sharing,
delta detection, and the hash-zero-iff-empty invariant.

Limits, stated plainly: the model is synthetic and single-threaded; it does
not execute postfiatd, does not cover the node database, caches, async
deferred reads, or the random traversal order in `getMissingNodes`, and its
leaf placement (shallowest uncontested branch) is the model's reading of the
split rules, not a measured upstream trace. Source claims above rest on the
cited lines; model results rest on the harness log.
