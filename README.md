# postfiatd SHAMap state tree analysis

Technical analysis of the SHAMap radix-16 ledger state tree in postfiatd at
pinned commit `0085a1ff885d6a446369cf73a4430f75af22be55`: node types and wire
encoding, hash-prefix domain separation and inner/leaf hashing, node-ID
masking, node fetch and missing-node discovery, peer node acceptance,
proof paths, and tree invariants. Every source claim cites an exact
`path:line` in the pinned tree.

A stdlib-only Python model (`evidence/2026-12-27-shamap/harness/model.py`)
re-implements the branch-selection and hash-order rules and checks them on
synthetic inputs. It does not execute postfiatd.

## Layout

- `evidence/2026-12-27-shamap/REPORT.md` — cited analysis
- `evidence/2026-12-27-shamap/INDEX.md` — file index and reproduction steps
- `evidence/2026-12-27-shamap/harness/model.py` — synthetic model, 56 cases
- `evidence/2026-12-27-shamap/logs/` — unedited harness output (JSON + log)
- `evidence/2026-12-27-shamap/scripts/verify-upstream-pin.sh` — anchor check
- `evidence/2026-12-27-shamap/MANIFEST.sha256` — checksums of the evidence set
- `ci-evidence.md` — what CI runs and what it proves

## Reproduce

```sh
python3 evidence/2026-12-27-shamap/harness/model.py
bash evidence/2026-12-27-shamap/scripts/verify-upstream-pin.sh
cd evidence/2026-12-27-shamap && sha256sum -c MANIFEST.sha256
```
