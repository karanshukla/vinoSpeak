# Security

## Local processing and privacy

Speech synthesis runs locally on your hardware and plays to your speakers or
writes to `--output` (no audio is saved by default). No account or network
access is needed at runtime.

OpenVINO bundles `openvino_telemetry` (Google Analytics), which defaults to
enabled unless opted out; vinoSpeak blocks `openvino_telemetry` from importing
while leaving `~/intel/openvino_telemetry` untouched for other tools. Outbound
network traffic only happens during installation and explicit Hugging Face
model downloads, which are verified against pinned SHA-256 digests.

Audio files written with `--output` inherit your default umask and are not
deleted automatically.

## HTTP server (`vinospeak --http`)

`--http` is the only mode that listens on a socket. Requests return synthesized
audio and never read local files or play on speakers:

- Binds to `127.0.0.1` by default. Binding to another address requires
  `VINOSPEAK_API_KEY`, checked in constant time on `Authorization: Bearer <key>`.
  Use TLS or a trusted network when serving off-host.
- Without an API key, non-loopback `Host` headers are rejected (DNS rebinding
  protection), and only `application/json` bodies are accepted (preventing
  cross-origin browser requests without CORS preflight).
- Requests enforce body size, input length, speed range, and SSML break limits.
  Stderr logs record only request path and status, never input text.

## Model verification

`vino_speak/model_pins.json` pins `OpenVINO/Kokoro-82M-int8-ov` to a commit
with per-file SHA-256 digests and sizes. Downloads verify every file and remove
mismatches on failure. After verification, `.vinospeak-verified` lets subsequent
runs use a fast size check unless the stamp is missing or outdated.
`vinospeak-doctor` always repeats full SHA-256 verification.

The two German voices (`soniqo/Kokoro-82M-German-*-ONNX`) are pinned and verified
the same way, in `vino_speak/german_*_pins.json`; the doctor doesn't re-hash them.

- Pinning detects post-pin tampering, not malicious files present at the pinned
  commit itself.
- LFS weights and voices are cross-checked against Hugging Face Hub API hashes;
  remaining files are hashed after download.
- A populated `--model-dir` is trusted unchecked (`.bin` voices and OpenVINO IRs
  are parsed directly, so only pass trusted directories).
- `python scripts/update_pins.py [REVISION]` is manual so diffs can be reviewed.

## Translation model

`--download-translation-model` (or **Settings → Translation** in the GUI)
fetches `arankays/SmolLM3-3B-int4-cw-ov` pinned by commit and SHA-256 in
`vino_speak/translation_pins.json`. It is never downloaded automatically and
runs locally.

## Voice path restriction

Voices resolve as `voices/<name>.bin` under the model directory and must match a
Kokoro identifier (`xx_name`), rejecting path traversal before opening any file.

## ovfetch integration

If `ovfetch` is on `PATH`, `vinospeak-doctor` runs `ovfetch detect` read-only.
vinoSpeak never invokes `ovfetch install`.

If an NPU compiler was installed to `~/.local/lib/ovfetch-npu` via
`ovfetch npu install`, vinoSpeak `dlopen`s the libraries listed in
`ovfetch-preload.txt` before opening the NPU, without modifying that prefix.

## Reporting a vulnerability

Use GitHub's private vulnerability reporting (**Security → Report a vulnerability**)
rather than opening a public issue. This is a spare-time personal project with
best-effort response.
