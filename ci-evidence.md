# CI evidence

Two workflows run on push and manual dispatch:

- `.github/workflows/ci.yml` ("evidence"):
  1. Runs the synthetic harness and asserts `overall_pass` with
     `passed == total`, printing the full SHA-256 digest.
  2. Runs `scripts/verify-upstream-pin.sh`, which fetches postfiatd at the
     pinned commit `0085a1ff885d6a446369cf73a4430f75af22be55`, checks HEAD
     equals the pin, and greps the source anchors cited in `REPORT.md`.
     Anchors only: upstream code is not built or executed.
  3. Verifies `MANIFEST.sha256` with `sha256sum -c`.
  4. Tamper check: appends one byte to a copy of `REPORT.md` and requires
     `sha256sum -c` to fail.
  5. Clean-clone check: a second checkout of the same commit reruns the
     harness and byte-compares JSON and log against the committed logs,
     then re-verifies the manifest.
- `.github/workflows/tamper-abort.yml` ("tamper-abort"): flips one byte in a
  copy of the harness log and requires manifest verification to abort with
  a nonzero exit; the job fails if tampering goes undetected.

What this proves: the model is deterministic and reproducible from a clean
checkout, the evidence set is internally consistent and tamper-evident, and
the cited anchors exist at the pinned upstream commit. It does not prove
upstream runtime behaviour; the harness is a synthetic model and no
postfiatd code runs in CI.
