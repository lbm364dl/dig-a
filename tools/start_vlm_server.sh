#!/usr/bin/env bash
# Launch the local DigaVLM llama.cpp multimodal server (auto-detects CUDA GPU or pure CPU).
# DigaVLM automatically detects http://127.0.0.1:18795 (or $DIGA_VLM_SERVER) with 0s load time.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: start_vlm_server.sh [--cpu | --cuda] [--dry-run] [QUANT]

Options:
  --cpu         Force pure-CPU mode (overrides DIGA_DEVICE)
  --cuda        Force CUDA GPU mode (overrides DIGA_DEVICE)
  --dry-run     Print resolved mode, binary, quant, threads/slots, and command without starting
  -h, --help    Show this help message

Environment:
  DIGA_DEVICE=auto|cuda|cpu   Device selection (default: auto; CUDA_VISIBLE_DEVICES="" selects cpu)
  DIGA_VLM_QUANT              GGUF quantization (GPU default: HYBRID_Q4MLP fallback Q6_K; CPU default: Q4_K_M fallback Q6_K)
  DIGA_VLM_MMPROJ             Vision projector filename (default: mmproj-q8_0.gguf fallback mmproj-f16.gguf)
  DIGA_VLM_PORT               Listen port (default: 18795)
  DIGA_VLM_SLOTS              Concurrent slots (GPU default: 4; CPU default: 1)
  DIGA_VLM_CTX                CPU context size (CPU default: 12288)
  DIGA_CPU_THREADS            CPU decode threads (default: physical cores capped at 16)
  DIGA_CPU_THREADS_BATCH      CPU prompt/vision batch threads (default: physical cores capped at 24)
  DIGA_VLM_IMAGE_MAX_TOKENS   Override --image-max-tokens (default: 2800)
  DIGA_VLM_SPEC               Enable ngram-simple speculative decoding (default: 1; set 0 to disable)
  DIGA_VLM_SPEC_N             Speculative ngram-simple match size n (default: 2)
  DIGA_VLM_SPEC_M             Speculative ngram-simple draft size m (default: 4)
EOF
}

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEVICE_REQ="${DIGA_DEVICE:-auto}"
DRY_RUN=0
POS_QUANT=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --cpu)
      DEVICE_REQ="cpu"
      shift
      ;;
    --cuda|--gpu)
      DEVICE_REQ="cuda"
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    -*)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
    *)
      if [[ -n "$POS_QUANT" ]]; then
        echo "Unexpected extra argument: $1" >&2
        usage >&2
        exit 2
      fi
      POS_QUANT="$1"
      shift
      ;;
  esac
done

detect_physical_cores() {
  local cap="${1:-16}"
  local cores=""
  if command -v lscpu >/dev/null 2>&1; then
    cores="$(lscpu -p=CORE,SOCKET 2>/dev/null | grep -v '^#' | sort -u | wc -l | tr -d ' ')"
  fi
  if [[ -z "$cores" || ! "$cores" =~ ^[0-9]+$ || "$cores" -lt 1 ]]; then
    if command -v sysctl >/dev/null 2>&1; then
      cores="$(sysctl -n hw.physicalcpu 2>/dev/null || true)"
    fi
  fi
  if [[ -z "$cores" || ! "$cores" =~ ^[0-9]+$ || "$cores" -lt 1 ]]; then
    cores="$(nproc 2>/dev/null || echo 4)"
  fi
  if [[ "$cores" -gt "$cap" ]]; then
    cores="$cap"
  fi
  echo "$cores"
}

resolve_device() {
  case "${DEVICE_REQ,,}" in
    cuda|gpu)
      echo "cuda"
      ;;
    cpu)
      echo "cpu"
      ;;
    auto)
      local cuda_hidden=0
      if [[ "${CUDA_VISIBLE_DEVICES+set}" == "set" ]]; then
        case "${CUDA_VISIBLE_DEVICES,,}" in
          ""|none|-1) cuda_hidden=1 ;;
        esac
      fi
      if [[ "$cuda_hidden" -eq 0 ]] && command -v nvidia-smi >/dev/null 2>&1 && nvidia-smi -L >/dev/null 2>&1; then
        echo "cuda"
      else
        echo "cpu"
      fi
      ;;
    *)
      echo "Invalid DIGA_DEVICE='$DEVICE_REQ' (expected auto, cuda, or cpu)" >&2
      exit 2
      ;;
  esac
}

MODE="$(resolve_device)"
PORT="${DIGA_VLM_PORT:-18795}"
if [[ -n "${DIGA_MODELS_DIR:-}" ]]; then
  MODELS_DIR="$DIGA_MODELS_DIR"
elif [[ -d "$ROOT/weights" ]]; then
  MODELS_DIR="$ROOT/weights"
else
  MODELS_DIR="${HOME}/.cache/dig-a/models"
fi
GGUF_DIR="$MODELS_DIR/diga_vlm/gguf"
if [[ -n "${DIGA_VLM_MMPROJ:-}" ]]; then
  MMPROJ="$GGUF_DIR/$DIGA_VLM_MMPROJ"
elif [[ -f "$GGUF_DIR/mmproj-q8_0.gguf" ]]; then
  MMPROJ="$GGUF_DIR/mmproj-q8_0.gguf"
else
  MMPROJ="$GGUF_DIR/mmproj-f16.gguf"
fi
SPEC_ENABLED="${DIGA_VLM_SPEC:-1}"
SPEC_N="${DIGA_VLM_SPEC_N:-2}"
SPEC_M="${DIGA_VLM_SPEC_M:-4}"
SPEC_ARGS=()

if [[ "$MODE" == "cuda" ]]; then
  if [[ -n "$POS_QUANT" ]]; then
    QUANT="$POS_QUANT"
  elif [[ -n "${DIGA_VLM_QUANT:-}" ]]; then
    QUANT="$DIGA_VLM_QUANT"
  elif [[ -f "$GGUF_DIR/diga-vlm-HYBRID_Q4MLP.gguf" ]]; then
    QUANT="HYBRID_Q4MLP"
  else
    QUANT="Q6_K"
  fi
  SLOTS="${DIGA_VLM_SLOTS:-4}"
  MODEL="$GGUF_DIR/diga-vlm-${QUANT}.gguf"
  if [[ ! -f "$MODEL" || ! -f "$MMPROJ" ]]; then
    echo "Missing GGUF weights ($MODEL / $MMPROJ)" >&2
    exit 1
  fi

  RS_DIR="$ROOT/weights/llama_cpp_rs_replay"
  if [[ "$SPEC_ENABLED" != "0" && -x "$RS_DIR/llama-server" ]]; then
    SERVER_BIN="$RS_DIR/llama-server"
    CUDA_DIRS="$RS_DIR:$RS_DIR/cuda_lib"
    SPEC_ARGS=(--spec-type ngram-simple --spec-ngram-simple-size-n "$SPEC_N" --spec-ngram-simple-size-m "$SPEC_M")
  else
    SERVER_BIN="$ROOT/weights/llama_cpp/llama-server"
    CUDA_DIRS="$ROOT/weights/llama_cpp"
  fi
  for d in /usr/local/lib/ollama/cuda_v12 /usr/local/cuda/lib64 /usr/lib/x86_64-linux-gnu; do
    if [[ -d "$d" ]]; then
      CUDA_DIRS="${CUDA_DIRS}:${d}"
    fi
  done

  IMG_MAX="${DIGA_VLM_IMAGE_MAX_TOKENS:-2800}"
  CMD=(
    "$SERVER_BIN"
    --model "$MODEL"
    --mmproj "$MMPROJ"
    -np "$SLOTS" -kvu -ngl 99 -c 24576 --kv-unified-per-slot 10240
    -ctk f16 -ctv f16 -ub 1024 -fa on --no-cache-idle-slots --reasoning off
    --image-min-tokens 64 --image-max-tokens "$IMG_MAX" --no-webui
    "${SPEC_ARGS[@]}"
    --host 127.0.0.1 --port "$PORT"
  )

  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "mode: GPU"
    echo "binary: $SERVER_BIN"
    echo "quant: $QUANT"
    echo "mmproj: $(basename "$MMPROJ")"
    echo "slots: $SLOTS"
    echo "spec: $([[ ${#SPEC_ARGS[@]} -gt 0 ]] && echo "ngram-simple (n=${SPEC_N}, m=${SPEC_M})" || echo "off")"
    printf 'command: LD_LIBRARY_PATH=%q' "${CUDA_DIRS}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    printf ' %q' "${CMD[@]}"
    printf '\n'
    exit 0
  fi

  export LD_LIBRARY_PATH="${CUDA_DIRS}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  exec "${CMD[@]}"
else
  if [[ -n "$POS_QUANT" ]]; then
    QUANT="$POS_QUANT"
  elif [[ -n "${DIGA_VLM_QUANT:-}" ]]; then
    QUANT="$DIGA_VLM_QUANT"
  elif [[ -f "$GGUF_DIR/diga-vlm-Q4_K_M.gguf" ]]; then
    QUANT="Q4_K_M"
  elif [[ -f "$GGUF_DIR/diga-vlm-HYBRID_Q4MLP.gguf" ]]; then
    QUANT="HYBRID_Q4MLP"
  else
    QUANT="Q6_K"
  fi

  MODEL="$GGUF_DIR/diga-vlm-${QUANT}.gguf"
  if [[ ! -f "$MODEL" || ! -f "$MMPROJ" ]]; then
    echo "Missing GGUF weights ($MODEL / $MMPROJ)" >&2
    exit 1
  fi

  CPU_DIR="$ROOT/weights/llama_cpp_cpu"
  if [[ -x "$CPU_DIR/llama-server" ]]; then
    SERVER_BIN="$CPU_DIR/llama-server"
    if [[ "$SPEC_ENABLED" != "0" ]]; then
      SPEC_ARGS=(--spec-type ngram-simple --spec-ngram-simple-size-n "$SPEC_N" --spec-ngram-simple-size-m "$SPEC_M")
    fi
  elif command -v llama-server >/dev/null 2>&1; then
    SERVER_BIN="$(command -v llama-server)"
    if [[ "$SPEC_ENABLED" != "0" ]]; then
      SPEC_ARGS=(--spec-type ngram-simple --spec-ngram-simple-size-n "$SPEC_N" --spec-ngram-simple-size-m "$SPEC_M")
    fi
  else
    echo "Missing pure-CPU llama-server ($CPU_DIR/llama-server or system PATH)" >&2
    exit 1
  fi

  SLOTS="${DIGA_VLM_SLOTS:-1}"
  CTX="${DIGA_VLM_CTX:-12288}"
  if [[ -n "${DIGA_CPU_THREADS:-}" ]]; then
    THREADS="$DIGA_CPU_THREADS"
    THREADS_BATCH="${DIGA_CPU_THREADS_BATCH:-$THREADS}"
  else
    THREADS="$(detect_physical_cores 16)"
    THREADS_BATCH="${DIGA_CPU_THREADS_BATCH:-$(detect_physical_cores 24)}"
  fi
  IMG_MAX="${DIGA_VLM_IMAGE_MAX_TOKENS:-2800}"

  CMD=(
    "$SERVER_BIN"
    --model "$MODEL"
    --mmproj "$MMPROJ"
    -ngl 0 -np "$SLOTS" -c "$CTX" -t "$THREADS" -tb "$THREADS_BATCH"
    -ub 512 -fa on --no-cache-idle-slots --reasoning off
    --image-min-tokens 64 --image-max-tokens "$IMG_MAX" --no-webui
    "${SPEC_ARGS[@]}"
    --host 127.0.0.1 --port "$PORT"
  )

  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "mode: CPU"
    echo "binary: $SERVER_BIN"
    echo "quant: $QUANT"
    echo "mmproj: $(basename "$MMPROJ")"
    echo "threads: $THREADS (batch: $THREADS_BATCH)"
    echo "slots: $SLOTS"
    echo "spec: $([[ ${#SPEC_ARGS[@]} -gt 0 ]] && echo "ngram-simple (n=${SPEC_N}, m=${SPEC_M})" || echo "off")"
    printf 'command: CUDA_VISIBLE_DEVICES=""'
    printf ' %q' "${CMD[@]}"
    printf '\n'
    exit 0
  fi

  export CUDA_VISIBLE_DEVICES=""
  exec "${CMD[@]}"
fi
