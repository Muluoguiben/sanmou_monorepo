---
name: sanmou-client-control
description: Observe a visible Sanmou / NSLG Windows game window via capture-only bridge v2 or diagnose failed captures. No game input or legacy controller installation. Skip Desktop Advisor browser tests.
---

# Sanmou client observation

## Retired controller

The user-writable Highest scheduled controller is disabled. Do not install,
start, invoke or recommend its PowerShell/BAT entry points, including existing
copies under LOCALAPPDATA or the Desktop. General UAC consent does not make
user-writable code a trusted elevated component. Repository tombstones do not
remove existing tasks/copies: any retirement on a user's machine is a separate,
explicitly scoped operation. Do not stop or restart the game for this change.

High-integrity observation remains blocked when the ordinary capture process
cannot access the target. Do not elevate repo Python, register a Highest task,
or reuse an old unauthenticated TCP bridge. A protected signed broker and its
independent security evidence remain required before that boundary can change.

## Observe-only workflow

Apply the [game safety checklist](../sanmou-computer-use-safety/SKILL.md) before capture.

1. Use an existing user-provided or privacy-approved screenshot when possible.
2. For a coordinated live observation, use `WindowsBridgeCaptureAdapter` and
   `CaptureBridgeClient` with the matching protocol-v2 `win_bridge_server.py`.
   See the [bridge runbook](../../../docs/runbooks/bridge-architecture.md) for authentication and environment setup.
3. The user must already have made the target visible and non-minimized. A failed
   capture is a blocker. Never restore, foreground, move or click the window.
4. The server accepts observation commands only. There is no control opt-in.
   Never switch to GUI, keyboard or mouse input when capture is blocked.
5. Check the request ID, target identity, geometry, SHA256 and capture time.
   A timeout, invalid frame or obsolete peer invalidates the connection. A new
   observation must use a fresh connection and request-bound server timestamp.
6. Do not print or store authentication tokens, account details or raw images
   in reports, logs, memory or commits. No automatic privacy approval or publish.

## Context-Efficient Screenshot Workflow

For live capture, prefer window-scoped WGC. A DXGI desktop crop may include
occluding windows. Capture one authorized fresh full frame to a private
temporary directory.
Record only its SHA256, dimensions, window identity and server capture time.
Inspect one resized preview (long edge up to 1280 px). Reuse SHA-bound facts
instead of loading the same frame repeatedly. Narrow subsequent inspection to
the relevant crop or structured vision output. Keep lossless evidence private
until explicit human privacy review. Follow the operator’s retention and
cleanup policy. Do not remove recordings or user files. Synthetic/replay evidence
must never be described as real-client or model-exercised validation.
