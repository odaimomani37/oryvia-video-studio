# Contributing

Thanks for looking at Oryvia Video Studio.

1. Open an issue before larger changes so the approach can be agreed first.
2. Keep the local-only design: no cloud render, no CUDA-only assumptions.
3. An unmeasured claim is labelled as one. If a model or preset fails visual QA, say so in the README instead of quietly removing it.
4. Run `.venv/bin/python -m unittest discover -s tests -v` and `node --check web/app.js` before opening a PR.

Model weights and `~/Library/Application Support/OryviaVideoStudio` stay out of the repository.
