#!/bin/sh
# Run inside a Vast image with NVIDIA, zstd, curl and supervisor.
set -eu
dir=/workspace/mechanic-gpu
version=0.40.18
hash=b82649006cb5b54ed1237fa2d1a26a7f939a4fd03150033759acbff7ff315adf
umask 077
mkdir -p "$dir"
if [ ! -x "$dir/runtime/bin/ollama" ] || [ "$(cat "$dir/runtime-version" 2>/dev/null || true)" != "$version" ]; then
    archive=$(mktemp "$dir/.ollama.XXXXXXXX")
    trap 'rm -f "$archive"' EXIT
    curl -fLsS --retry 3 "https://github.com/ollama/ollama/releases/download/v$version/ollama-linux-amd64.tar.zst" -o "$archive"
    echo "$hash  $archive" | sha256sum -c -
    mkdir -p "$dir/runtime"
    tar --zstd -xf "$archive" -C "$dir/runtime"
    echo "$version" > "$dir/runtime-version"
fi
install -m 644 "$(dirname "$0")/ollama.conf" /etc/supervisor/conf.d/mechanic-ollama.conf
supervisorctl reread
supervisorctl update
supervisorctl start mechanic-ollama >/dev/null || supervisorctl status mechanic-ollama | grep -q RUNNING
curl -fsS --retry 10 --retry-connrefused http://127.0.0.1:11434/api/pull -d '{"model":"qwen2.5:7b","stream":false}'
curl -fsS http://127.0.0.1:11434/api/chat -d '{"model":"qwen2.5:7b","stream":false,"messages":[{"role":"user","content":"OK"}],"options":{"num_thread":4,"num_predict":2},"keep_alive":-1}'
