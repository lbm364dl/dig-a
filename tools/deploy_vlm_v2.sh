#!/usr/bin/env bash
# Stage, merge, GGUF-export (mmproj f16/q8_0 + F16 -> HYBRID_Q4MLP, Q6_K & Q4_K_M), and optionally activate DigaVLM.
# Safe to re-run: tracks the pulled adapter's SHA-256 so completed stages are skipped when unchanged
# and automatically rebuilt when a newer adapter lands in GCS.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT="${DIGA_GCP_PROJECT:-}"
BASE_MODEL="datalab-to/chandra-ocr-2"
GCS_BUCKET="${DIGA_GCS_BUCKET:-}"
GCS_ADAPTER="${GCS_BUCKET:+${GCS_BUCKET%/}/weights/diga_vlm_v2/best_adapter}"
STAGE_DIR="$ROOT/weights/diga_vlm_v2"
CONVERTER_DIR="/tmp/llama-cpp-latest"
ACTIVATE=0
FORCE=0

usage() {
  cat <<'EOF'
Usage: tools/deploy_vlm_v2.sh [options]

Options:
  --gcs-adapter URI    GCS adapter URI (default: ${DIGA_GCS_BUCKET}/weights/diga_vlm_v2/best_adapter;
                       falls back to sibling last_adapter if best_adapter is missing)
  --stage-dir DIR      Local staging directory (default: <repo>/weights/diga_vlm_v2)
  --converter-dir DIR  llama.cpp source directory containing convert_hf_to_gguf.py (default: /tmp/llama-cpp-latest)
  --activate           Atomically flip symlinks under <repo>/weights/diga_vlm/ to the staged v2 artifacts
  --project ID         GCP project ID for gcloud storage calls (default: $DIGA_GCP_PROJECT or gcloud default)
  --force              Re-run merge, GGUF export, and quantization even if adapter SHA-256 is unchanged
  -h, --help           Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --gcs-adapter)
      [[ $# -ge 2 ]] || { echo "Missing value for --gcs-adapter" >&2; exit 2; }
      GCS_ADAPTER="$2"
      shift 2
      ;;
    --stage-dir)
      [[ $# -ge 2 ]] || { echo "Missing value for --stage-dir" >&2; exit 2; }
      STAGE_DIR="$2"
      shift 2
      ;;
    --converter-dir)
      [[ $# -ge 2 ]] || { echo "Missing value for --converter-dir" >&2; exit 2; }
      CONVERTER_DIR="$2"
      shift 2
      ;;
    --project)
      [[ $# -ge 2 ]] || { echo "Missing value for --project" >&2; exit 2; }
      PROJECT="$2"
      shift 2
      ;;
    --activate)
      ACTIVATE=1
      shift
      ;;
    --force)
      FORCE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$GCS_ADAPTER" ]]; then
  echo "ERROR: Missing GCS adapter URI. Pass --gcs-adapter gs://<bucket>/weights/diga_vlm_v2/best_adapter or set DIGA_GCS_BUCKET." >&2
  usage >&2
  exit 2
fi

ML_PYTHON="$ROOT/.venv-ml/bin/python"
CONVERTER_PY="$CONVERTER_DIR/convert_hf_to_gguf.py"
QUANTIZE_BIN="$ROOT/weights/llama_cpp/llama-quantize"
ACTIVE_DIR="$ROOT/weights/diga_vlm"

if [[ ! -x "$ML_PYTHON" ]]; then
  echo "ERROR: ML Python not found or not executable: $ML_PYTHON" >&2
  exit 1
fi
if [[ ! -f "$CONVERTER_PY" ]]; then
  echo "ERROR: GGUF converter not found: $CONVERTER_PY" >&2
  echo "Clone llama.cpp first: git clone --depth 1 https://github.com/ggml-org/llama.cpp \"$CONVERTER_DIR\"" >&2
  exit 1
fi
if [[ ! -x "$QUANTIZE_BIN" ]]; then
  echo "ERROR: llama-quantize binary not found or not executable: $QUANTIZE_BIN" >&2
  exit 1
fi

mkdir -p "$STAGE_DIR"
STAGE_DIR="$(cd "$STAGE_DIR" && pwd)"
ADAPTER_DIR="$STAGE_DIR/best_adapter"
MERGED_DIR="$STAGE_DIR/merged"
GGUF_DIR="$STAGE_DIR/gguf"
F16_GGUF="$GGUF_DIR/diga-vlm-v2-F16.gguf"
MMPROJ_GGUF="$GGUF_DIR/mmproj-f16.gguf"
MMPROJ_Q8_GGUF="$GGUF_DIR/mmproj-q8_0.gguf"
HYBRID_GGUF="$GGUF_DIR/diga-vlm-HYBRID_Q4MLP.gguf"
Q6K_GGUF="$GGUF_DIR/diga-vlm-Q6_K.gguf"
Q4KM_GGUF="$GGUF_DIR/diga-vlm-Q4_K_M.gguf"

mkdir -p "$ADAPTER_DIR" "$GGUF_DIR"

cleanup_temps() {
  rm -rf "$STAGE_DIR/merged.tmp"
  rm -f \
    "$GGUF_DIR/.mmproj-f16.tmp.gguf" \
    "$GGUF_DIR/.mmproj-q8_0.tmp.gguf" \
    "$GGUF_DIR/.diga-vlm-v2-F16.tmp.gguf" \
    "$GGUF_DIR/.diga-vlm-HYBRID_Q4MLP.tmp.gguf" \
    "$GGUF_DIR/.diga-vlm-Q6_K.tmp.gguf" \
    "$GGUF_DIR/.diga-vlm-Q4_K_M.tmp.gguf" \
    "$F16_GGUF"
}
trap cleanup_temps EXIT

GCLOUD_PROJECT_ARGS=()
if [[ -n "$PROJECT" ]]; then
  export CLOUDSDK_CORE_PROJECT="$PROJECT"
  GCLOUD_PROJECT_ARGS=(--project="$PROJECT")
fi

# 1. Resolve and pull LoRA adapter from GCS (fall back to sibling last_adapter if best_adapter is missing)
SRC_ADAPTER="${GCS_ADAPTER%/}"
if ! gcloud storage ls "${GCLOUD_PROJECT_ARGS[@]}" "${SRC_ADAPTER}/adapter_model.safetensors" >/dev/null 2>&1; then
  if [[ "$SRC_ADAPTER" == */best_adapter ]]; then
    FALLBACK_ADAPTER="${SRC_ADAPTER%/best_adapter}/last_adapter"
    echo "[1/5] best_adapter missing at ${SRC_ADAPTER}; checking ${FALLBACK_ADAPTER}..."
    if gcloud storage ls "${GCLOUD_PROJECT_ARGS[@]}" "${FALLBACK_ADAPTER}/adapter_model.safetensors" >/dev/null 2>&1; then
      SRC_ADAPTER="$FALLBACK_ADAPTER"
    else
      echo "ERROR: Neither ${SRC_ADAPTER} nor ${FALLBACK_ADAPTER} contains adapter_model.safetensors." >&2
      exit 1
    fi
  else
    echo "ERROR: Adapter not found in GCS: ${SRC_ADAPTER}/adapter_model.safetensors" >&2
    exit 1
  fi
fi

echo "[1/5] Syncing adapter from ${SRC_ADAPTER} -> ${ADAPTER_DIR}"
gcloud storage rsync -r "${GCLOUD_PROJECT_ARGS[@]}" "$SRC_ADAPTER" "$ADAPTER_DIR"

if [[ ! -s "$ADAPTER_DIR/adapter_model.safetensors" ]]; then
  echo "ERROR: Synced adapter missing $ADAPTER_DIR/adapter_model.safetensors" >&2
  exit 1
fi

ADAPTER_SHA="$(sha256sum "$ADAPTER_DIR/adapter_model.safetensors" | awk '{print $1}')"
echo "      Adapter SHA-256: $ADAPTER_SHA"

# 2. Merge LoRA into base model
if [[ "$FORCE" -eq 0 && -f "$MERGED_DIR/config.json" && -f "$MERGED_DIR/.adapter_sha256" ]] \
   && [[ "$(cat "$MERGED_DIR/.adapter_sha256")" == "$ADAPTER_SHA" ]]; then
  echo "[2/5] Merged model already up to date at $MERGED_DIR (skipping)"
else
  echo "[2/5] Merging LoRA adapter into ${BASE_MODEL} -> ${MERGED_DIR}"
  rm -rf "$STAGE_DIR/merged.tmp"
  PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}" "$ML_PYTHON" - "$ADAPTER_DIR" "$STAGE_DIR/merged.tmp" "$BASE_MODEL" <<'PY'
import sys
from diga.models.vlm_reader import merge_lora_adapter

adapter_dir, out_dir, base_model = sys.argv[1], sys.argv[2], sys.argv[3]
merged_path = merge_lora_adapter(adapter_dir, out_dir, base_model=base_model)
print(f"Merged checkpoint written to {merged_path}", flush=True)
PY
  printf '%s\n' "$ADAPTER_SHA" > "$STAGE_DIR/merged.tmp/.adapter_sha256"
  rm -rf "$MERGED_DIR"
  mv "$STAGE_DIR/merged.tmp" "$MERGED_DIR"
fi

# 3. Export vision projector (mmproj-f16.gguf) and text F16 GGUF -> 4. Quantize Q6_K & Q4_K_M
CONVERTER_PYTHONPATH="$CONVERTER_DIR/gguf-py${PYTHONPATH:+:$PYTHONPATH}"

if [[ "$FORCE" -eq 0 && -s "$MMPROJ_GGUF" && -s "$MMPROJ_Q8_GGUF" && -f "$GGUF_DIR/.mmproj_sha256" ]] \
   && [[ "$(cat "$GGUF_DIR/.mmproj_sha256")" == "$ADAPTER_SHA" ]]; then
  echo "[3/5] mmproj-f16.gguf and mmproj-q8_0.gguf already up to date (skipping)"
else
  echo "[3/5] Exporting mmproj-f16.gguf -> ${MMPROJ_GGUF}"
  PYTHONPATH="$CONVERTER_PYTHONPATH" "$ML_PYTHON" "$CONVERTER_PY" \
    "$MERGED_DIR" \
    --mmproj \
    --outtype f16 \
    --outfile "$GGUF_DIR/.mmproj-f16.tmp.gguf"
  mv -f "$GGUF_DIR/.mmproj-f16.tmp.gguf" "$MMPROJ_GGUF"

  echo "[3/5] Exporting mmproj-q8_0.gguf -> ${MMPROJ_Q8_GGUF}"
  PYTHONPATH="$CONVERTER_PYTHONPATH" "$ML_PYTHON" "$CONVERTER_PY" \
    "$MERGED_DIR" \
    --mmproj \
    --outtype q8_0 \
    --outfile "$GGUF_DIR/.mmproj-q8_0.tmp.gguf"
  mv -f "$GGUF_DIR/.mmproj-q8_0.tmp.gguf" "$MMPROJ_Q8_GGUF"

  printf '%s\n' "$ADAPTER_SHA" > "$GGUF_DIR/.mmproj_sha256"
fi

if [[ "$FORCE" -eq 0 && -s "$HYBRID_GGUF" && -s "$Q6K_GGUF" && -s "$Q4KM_GGUF" && -f "$GGUF_DIR/.quant_sha256" ]] \
   && [[ "$(cat "$GGUF_DIR/.quant_sha256")" == "$ADAPTER_SHA" ]]; then
  echo "[4/5] HYBRID_Q4MLP, Q6_K and Q4_K_M GGUFs already up to date (skipping F16 export & quantization)"
else
  echo "[3/5] Exporting temporary F16 GGUF -> ${F16_GGUF}"
  PYTHONPATH="$CONVERTER_PYTHONPATH" "$ML_PYTHON" "$CONVERTER_PY" \
    "$MERGED_DIR" \
    --outtype f16 \
    --outfile "$GGUF_DIR/.diga-vlm-v2-F16.tmp.gguf"
  mv -f "$GGUF_DIR/.diga-vlm-v2-F16.tmp.gguf" "$F16_GGUF"

  CUDA_DIRS="$ROOT/weights/llama_cpp"
  for d in /usr/local/lib/ollama/cuda_v12 /usr/local/cuda/lib64 /usr/lib/x86_64-linux-gnu; do
    if [[ -d "$d" ]]; then
      CUDA_DIRS="${CUDA_DIRS}:${d}"
    fi
  done
  export LD_LIBRARY_PATH="${CUDA_DIRS}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

  echo "[4/5] Quantizing HYBRID_Q4MLP (Q6_K SSM/attn/embd/ffn_down + Q4_K MLP gate/up) -> ${HYBRID_GGUF}"
  "$QUANTIZE_BIN" \
    --output-tensor-type Q6_K \
    --token-embedding-type Q6_K \
    --tensor-type 'ssm_.*=q6_k' \
    --tensor-type 'attn_.*=q6_k' \
    --tensor-type 'ffn_down=q6_k' \
    "$F16_GGUF" "$GGUF_DIR/.diga-vlm-HYBRID_Q4MLP.tmp.gguf" Q4_K_M
  mv -f "$GGUF_DIR/.diga-vlm-HYBRID_Q4MLP.tmp.gguf" "$HYBRID_GGUF"

  echo "[4/5] Quantizing Q6_K -> ${Q6K_GGUF}"
  "$QUANTIZE_BIN" "$F16_GGUF" "$GGUF_DIR/.diga-vlm-Q6_K.tmp.gguf" Q6_K
  mv -f "$GGUF_DIR/.diga-vlm-Q6_K.tmp.gguf" "$Q6K_GGUF"

  echo "[4/5] Quantizing Q4_K_M -> ${Q4KM_GGUF}"
  "$QUANTIZE_BIN" "$F16_GGUF" "$GGUF_DIR/.diga-vlm-Q4_K_M.tmp.gguf" Q4_K_M
  mv -f "$GGUF_DIR/.diga-vlm-Q4_K_M.tmp.gguf" "$Q4KM_GGUF"

  rm -f "$F16_GGUF"
  printf '%s\n' "$ADAPTER_SHA" > "$GGUF_DIR/.quant_sha256"
fi

# 5. Optionally flip active symlinks under weights/diga_vlm/ atomically (v1 remains intact for rollback)
atomic_symlink() {
  local target="$1"
  local link_path="$2"
  local tmp_link="${link_path}.tmp.$$"
  ln -sfn "$target" "$tmp_link"
  mv -Tf "$tmp_link" "$link_path"
}

if [[ "$ACTIVATE" -eq 1 ]]; then
  for req in \
    "$ADAPTER_DIR/adapter_model.safetensors" \
    "$MERGED_DIR/config.json" \
    "$MMPROJ_GGUF" \
    "$MMPROJ_Q8_GGUF" \
    "$HYBRID_GGUF" \
    "$Q6K_GGUF" \
    "$Q4KM_GGUF"; do
    if [[ ! -s "$req" ]]; then
      echo "ERROR: Refusing to activate; missing required artifact: $req" >&2
      exit 1
    fi
  done

  mkdir -p "$ACTIVE_DIR/gguf"
  echo "[5/5] Atomically flipping active symlinks under ${ACTIVE_DIR} -> ${STAGE_DIR}"
  atomic_symlink "$ADAPTER_DIR" "$ACTIVE_DIR/best_adapter"
  atomic_symlink "$MERGED_DIR" "$ACTIVE_DIR/merged"
  atomic_symlink "$MMPROJ_GGUF" "$ACTIVE_DIR/gguf/mmproj-f16.gguf"
  atomic_symlink "$MMPROJ_Q8_GGUF" "$ACTIVE_DIR/gguf/mmproj-q8_0.gguf"
  atomic_symlink "$HYBRID_GGUF" "$ACTIVE_DIR/gguf/diga-vlm-HYBRID_Q4MLP.gguf"
  atomic_symlink "$Q6K_GGUF" "$ACTIVE_DIR/gguf/diga-vlm-Q6_K.gguf"
  atomic_symlink "$Q4KM_GGUF" "$ACTIVE_DIR/gguf/diga-vlm-Q4_K_M.gguf"
  echo "      Active symlinks updated (prior version artifacts remain untouched for instant rollback)."
else
  echo "[5/5] Staged only (pass --activate to flip symlinks under ${ACTIVE_DIR})."
fi

echo ""
echo "=== Staged DigaVLM artifacts ==="
ls -lh "$MMPROJ_GGUF" "$MMPROJ_Q8_GGUF" "$HYBRID_GGUF" "$Q6K_GGUF" "$Q4KM_GGUF"
echo ""
echo "Next steps:"
echo "  1. Restart llama-server on the new weights (after --activate): tools/start_vlm_server.sh"
echo "  2. Gate on locked unseen books:"
echo "     $ML_PYTHON -m diga.models.benchmark --mode diga-suite --condition clean --load-4bit --compare-baseline runs/benchmark_results.json"
echo "     $ML_PYTHON -m diga.models.benchmark --mode diga-suite --condition phone_photo --load-4bit --compare-baseline runs/benchmark_results.json"
