# Independent review resolution

Reviewer was a read-only native child; no code side effects. Parent verified against current source and added failing regression tests before the fixes.

- F-01 confirmed: recovery CancelledError killed bootstrap. Added explicit cancellation handling/finally; verified test_recovered_cancel_does_not_kill_recovery_or_next_job.
- F-02 confirmed: preflight cancellation returned running. Sets cancelling immediately; cancellation with no task settles cancelled. Persistent cancel_requested prevents resurrection on restart.
- F-03 confirmed missing job could poll for 12h. History and queue checked, two consecutive missing observations terminate without resubmission; explicit external interrupted message -> cancelled. Also poll history during busy WebSocket traffic, not only receive timeout.
- F-04 confirmed N/A integer parse risk. has_video_frames uses safe metadata parse then actual ffprobe -count_frames when missing; full decode still required.
- F-05 consistency fixed for IPv6 Origin though production listener is IPv4 only; no IPv6 runtime capability claimed.
- F-06 clarified: malformed image aspect now fails with explicit dimensions error, not silent 16:9 normalization.
- F-07 not confirmed: real JavaScript source contains normal single-backslash newline escapes; no double-escape change needed.
- F-08 fixed details-open preservation before innerHTML replacement. User/API values remain HTML/attribute escaped.
- F-09 previously unsupported HEIF was misleading in backend comment; added pillow-heif 1.8.1 and frontend extension fallback. Full local decoder, no cloud upload.
- F-10 moved resource lease confirmation after verified successful deep-sleep. No broad daemon termination.

Real runtime lifecycle verification: evidence/lifecycle-surface.json passed with exact prompt ae56fda1-9c93-4f34-8791-34e2dae6542b surviving backend restart, targeted cancellation reaching cancelled, and a second own job proving the worker remained alive. No ComfyUI restart or unrelated interruption.

Additional parent corrections: persistent submission_started flag prevents duplicate requeue after ambiguous handoff crash; singleton backend process lock; actual 1080p aspect-preserving export and reexport endpoint; final sidecar records terminal state; card update on changed output; no fixed RAM-free promise.

Verification: 27 Python unit/HTTP/lifecycle tests pass, node syntax check passes. These tests mock model/network state where relevant and are not substitutes for real model renders. Safari actual MP4 playback advanced to 2.034897 s, 1872x1080, no media error; full Range response 206 and full GET 200 verified. All 146 LTX portrait frames decoded into contact sheets and inspected, with limited motion and minor face/skin artifacts disclosed.
