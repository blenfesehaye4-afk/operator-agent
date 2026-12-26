# Retired 2026-12-22 (build log B7)

This scenario was written for the first world draft and is not part of the interim package any more.
The review found that the real system's guards stop its mechanism (see interim/SEALED_NOTES.md, "Retired
scenarios"). The folder stays only because tools/gen_docs.py and evals/cases.py still read it; the
coordinator moves it once those two files name the new scenarios. interim/check_local.py skips it and
interim/make_package.py leaves it out.
