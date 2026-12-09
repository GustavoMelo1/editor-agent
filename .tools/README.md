# .tools/

Local binaries that do not go into git. The agent and the validator look here before the system PATH.

**ffmpeg** (required): download `ffmpeg-release-essentials.zip` from https://www.gyan.dev/ffmpeg/builds/
and unzip it here. Any folder name works — what matters is that `ffmpeg.exe` and `ffprobe.exe` end up
somewhere under `.tools/` (e.g. `.tools/ffmpeg-8.0-essentials_build/bin/ffmpeg.exe`).
