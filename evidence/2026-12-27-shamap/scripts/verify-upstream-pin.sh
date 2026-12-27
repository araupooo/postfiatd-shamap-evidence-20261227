#!/usr/bin/env bash
# Anchors-only check: verifies the pinned upstream commit and that the
# source anchors cited in REPORT.md are present at that commit. It does
# not build or execute upstream code.
# If UPSTREAM_DIR points at a read-only text copy of the pinned tree,
# anchors are grepped there and no fetch happens; the pin itself is then
# taken as given by the caller. Otherwise the pin is fetched and HEAD
# is checked against it.
set -euo pipefail

PIN="0085a1ff885d6a446369cf73a4430f75af22be55"

if [ -n "${UPSTREAM_DIR:-}" ]; then
  cd "$UPSTREAM_DIR"
  echo "PIN ANCHORS FROM UPSTREAM_DIR (pin $PIN taken as given)"
else
  WORK="$(mktemp -d)"
  trap 'rm -rf "$WORK"' EXIT
  git init -q "$WORK/repo"
  git -C "$WORK/repo" remote add origin https://github.com/postfiatorg/postfiatd.git
  git -C "$WORK/repo" fetch -q --depth 1 origin "$PIN"
  git -C "$WORK/repo" checkout -q FETCH_HEAD
  HEAD="$(git -C "$WORK/repo" rev-parse HEAD)"
  if [ "$HEAD" != "$PIN" ]; then
    echo "PIN MISMATCH: HEAD=$HEAD expected=$PIN" >&2
    exit 1
  fi
  echo "PIN VERIFIED: $PIN"
  cd "$WORK/repo"
fi

grep -n "branchFactor = 16" src/xrpld/shamap/SHAMapInnerNode.h
grep -n "leafDepth = 64" src/xrpld/shamap/SHAMap.h
grep -n "wireTypeCompressedInner = 3" src/xrpld/shamap/SHAMapTreeNode.h
grep -n "tnACCOUNT_STATE = 4" src/xrpld/shamap/SHAMapTreeNode.h
grep -n "enum class SHAMapType" src/xrpld/shamap/SHAMapMissingNode.h
grep -n "class SHAMapMissingNode" src/xrpld/shamap/SHAMapMissingNode.h
grep -n "make_hash_prefix('M', 'I', 'N')" include/xrpl/protocol/HashPrefix.h
grep -n "make_hash_prefix('M', 'L', 'N')" include/xrpl/protocol/HashPrefix.h
grep -n "make_hash_prefix('T', 'X', 'N')" include/xrpl/protocol/HashPrefix.h
grep -n "make_hash_prefix('S', 'N', 'D')" include/xrpl/protocol/HashPrefix.h
grep -n "SHAMapInnerNode::updateHash()" src/xrpld/shamap/detail/SHAMapInnerNode.cpp
grep -n "getBranchCount() < 12" src/xrpld/shamap/detail/SHAMapInnerNode.cpp
grep -n "invalid CI node" src/xrpld/shamap/detail/SHAMapInnerNode.cpp
grep -n "SHAMapInnerNode::invariants" src/xrpld/shamap/detail/SHAMapInnerNode.cpp
grep -n "SHAMapLeafNode::invariants" src/xrpld/shamap/detail/SHAMapLeafNode.cpp
grep -n "selectBranch" src/xrpld/shamap/detail/SHAMapNodeID.cpp | head -1
grep -n "deserializeSHAMapNodeID" src/xrpld/shamap/detail/SHAMapNodeID.cpp
grep -n "SHAMap::fetchNodeNT" src/xrpld/shamap/detail/SHAMap.cpp | head -1
grep -n "Throw<SHAMapMissingNode>" src/xrpld/shamap/detail/SHAMap.cpp | head -1
grep -n "SHAMap::invariants" src/xrpld/shamap/detail/SHAMap.cpp
grep -n "SHAMap::getMissingNodes" src/xrpld/shamap/detail/SHAMapSync.cpp
grep -n "SHAMap::addKnownNode" src/xrpld/shamap/detail/SHAMapSync.cpp
grep -n "Leaf node position mismatch" src/xrpld/shamap/detail/SHAMapSync.cpp
grep -n "SHAMap::verifyProofPath" src/xrpld/shamap/detail/SHAMapSync.cpp
grep -n "SHAMap::compare" src/xrpld/shamap/detail/SHAMapDelta.cpp
grep -n "TaggedPointer::iterChildren" src/xrpld/shamap/detail/TaggedPointer.ipp

echo "UPSTREAM PIN CHECK PASS"
