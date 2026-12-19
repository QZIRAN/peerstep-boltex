# Desktop integration test

This manual workflow is restricted to the repository owner on main. It uses a single disposable Ubuntu 24.04 runner with read-only repository permission. It has no remote display, tunnel, service or persistent desktop. Do not run these scripts on a personal machine.

The job builds Peerstep from the selected revision, checks offline and public npm behavior, then exercises the real Linux desktop app on a fresh local Xvfb display. It fetches the [1.0.5 Linux .deb](https://github.com/SparcleHQ/sparcle.app/releases/tag/v1.0.5) and checks the signed checksum manifest against the [published minisign key](https://sparcle.app/trust/verify-download/) and an independently pinned asset digest before temporary extraction. The test runs the signed desktop program directly from that directory without installing it. It does not redistribute the desktop app.

GTK supplies the pack as a file drag. The test uses ordinary mouse and keyboard input, checks rendered text using OCR and fails if installation, approval, comparison or the paired trial cannot be confirmed. The timer starts at application launch after prerequisites and the pack are ready. Only windows in the launched application's process group are eligible for screenshots. A single-window FFmpeg recording is retained only after the two comparison checks, the recheck and the duration requirement pass. Diagnostic images expire after one day. An automated result requires manual review before any use as demonstration evidence.

The script and test plan were developed with OpenAI Codex. Neither a successful build nor an isolated screenshot is proof of a completed GUI flow.
