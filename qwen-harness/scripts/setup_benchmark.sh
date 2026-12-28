#!/usr/bin/env bash
# Download, build and run OWASP BenchmarkJava v1.2 for the harness evaluation.
#
# The Benchmark is a deliberately vulnerable Java web app with 2,740 test endpoints. It ships its
# own answer key (expectedresults-1.2.csv) and a crawler file (benchmark-crawler-http.xml) that lists
# the request for each endpoint. This script clones it, checks the toolchain, and (unless --no-run)
# builds and serves it on https://localhost:8443/benchmark/.
#
# The answer key stays in the Benchmark folder on the host and is passed to the scorer with
# --ground-truth. It is NEVER copied into the harness or an agent run, so there is no leakage.
set -euo pipefail

DEST="${BENCHMARK_DIR:-$HOME/BenchmarkJava}"
REPO="https://github.com/OWASP-Benchmark/BenchmarkJava.git"
REF=""          # empty = default branch (is v1.2); set with --ref <tag/branch>
RUN=1

usage() {
    cat <<'EOF'
Usage: setup_benchmark.sh [--dir <path>] [--ref <tag-or-branch>] [--no-run]

  --dir <path>   Where to clone/build (default: $HOME/BenchmarkJava, or $BENCHMARK_DIR)
  --no-run       Clone and verify only; do not build or start the server.
  --ref <ref>    Git tag or branch to check out (default: the repo default branch, which is v1.2).
  -h, --help     Show this help.

After it is serving, score the harness against it (from the harness folder, with the app running):

  python -m qwen_harness.benchmark.run \
      --app http://localhost:8765 --data ./data \
      --ground-truth <DIR>/expectedresults-1.2.csv \
      --crawler <DIR>/data/benchmark-crawler-http.xml \
      --out ./benchmark_results --size 100 --seed 1337
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --dir) DEST="$2"; shift 2 ;;
        --ref) REF="$2"; shift 2 ;;
        --no-run) RUN=0; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown option: $1" >&2; usage; exit 2 ;;
    esac
done

missing=""
command -v git  >/dev/null || missing="$missing git"
command -v java >/dev/null || missing="$missing java(JDK-11+)"
command -v mvn  >/dev/null || missing="$missing maven"
if [ -n "$missing" ]; then
    echo "Missing required tools:$missing" >&2
    echo "On Debian/Kali: sudo apt-get install -y git openjdk-17-jdk maven" >&2
    exit 1
fi

if [ -d "$DEST/.git" ]; then
    echo "Benchmark already cloned at $DEST (leaving it as is; delete it to re-clone)."
else
    echo "Cloning OWASP BenchmarkJava into $DEST ..."
    git clone --depth 1 ${REF:+--branch "$REF"} "$REPO" "$DEST"
fi

GT="$DEST/expectedresults-1.2.csv"
CRAWLER="$DEST/data/benchmark-crawler-http.xml"
for file in "$GT" "$CRAWLER"; do
    [ -f "$file" ] || { echo "Expected file not found: $file" >&2; exit 1; }
done

echo
echo "Answer key : $GT   ($(grep -c '^BenchmarkTest' "$GT" 2>/dev/null || echo '?') cases)"
echo "Crawler    : $CRAWLER"
echo
echo "Pass these to the scorer:"
echo "  --ground-truth $GT"
echo "  --crawler      $CRAWLER"
echo

if [ "$RUN" -eq 0 ]; then
    echo "--no-run set: not building or starting the server."
    echo "To serve it later:  (cd '$DEST' && ./runBenchmark.sh)"
    exit 0
fi

echo "Building and starting the Benchmark (Tomcat on https://localhost:8443/benchmark/) ..."
echo "Keep this terminal open while you run the scorer; press Ctrl-C to stop the server."
cd "$DEST"
exec ./runBenchmark.sh
