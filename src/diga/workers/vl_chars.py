"""R113: PaddleOCR-VL on crops, keeping what it was sure of. Run in an interpreter with torch and transformers >= 5 (dig-a finds one:
charconf.python()); the model is the HF copy PaddleX keeps (~/.paddlex/official_models/PaddleOCR-VL-1.6).

    python vl_chars.py MODEL_DIR PROMPT < images.json > readings.json
    python vl_chars.py MODEL_DIR PROMPT --serve        (as dig-a runs it: words.Worker)

images.json: a list of image paths. readings.json: one per image, {"text", "tokens": [[token, p, [[alternative, p], ...]], ...]},
greedy decoding; `p` is the probability the model gave the token it wrote, the alternatives are the next four it weighed at that
step. Digits are one token each in this model's vocabulary, so a digit's probability is the model's own certainty of that digit.

--serve (R134): the model stays loaded between requests, so dig-a can ask for the crops some at a time and give the GPU to another
run between two requests. A request is one line (a list of image paths), its answer one line ({"readings": [...]} or {"error"}),
after a line {"ready": true}. With DIGA_WORKER_WAIT=1 the imports are done first, off the device ({"imported": true}), and the model
is loaded when dig-a says the device is taken (any line)."""
import json
import os
import sys


def main(argv):
    model_dir, prompt = os.path.expanduser(argv[1]), argv[2]
    serve = "--serve" in argv[3:]
    out = sys.stdout
    if serve:              # the answers on the real stdout, whatever a library prints on fd 1 to stderr
        out = os.fdopen(os.dup(1), "w")
        os.dup2(2, 1)
    paths = None if serve else json.load(sys.stdin)
    import torch
    from PIL import Image
    from transformers import AutoModelForImageTextToText, AutoProcessor
    if serve and os.environ.get("DIGA_WORKER_WAIT") == "1":
        print(json.dumps({"imported": True}), file=out, flush=True)
        if not sys.stdin.readline():
            return
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model = AutoModelForImageTextToText.from_pretrained(model_dir, dtype=torch.bfloat16 if dev == "cuda" else torch.float32).to(dev).eval()
    proc = AutoProcessor.from_pretrained(model_dir)
    eos = proc.tokenizer.eos_token_id

    def read(paths):
        got = []
        for path in paths:
            img = Image.open(path).convert("RGB")
            msgs = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": prompt}]}]
            inp = proc.apply_chat_template(msgs, add_generation_prompt=True, tokenize=True, return_dict=True, return_tensors="pt").to(dev)
            with torch.no_grad():
                g = model.generate(**inp, max_new_tokens=256, do_sample=False, output_scores=True, return_dict_in_generate=True)
            seq = g.sequences[0][inp["input_ids"].shape[-1]:]
            toks = []
            for i, sc in enumerate(g.scores):
                tid = int(seq[i])
                if tid == eos:
                    break
                pr = torch.softmax(sc[0].float(), -1)
                top = torch.topk(pr, 5)
                alts = [[proc.tokenizer.decode([int(j)]), round(float(p), 4)] for p, j in zip(top.values, top.indices) if int(j) != tid]
                toks.append([proc.tokenizer.decode([tid]), round(float(pr[tid]), 4), alts[:4]])
            got.append({"text": "".join(t[0] for t in toks), "tokens": toks})
        return got

    if not serve:
        print(json.dumps(read(paths), ensure_ascii=False))
        return
    print(json.dumps({"ready": True}), file=out, flush=True)
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            res = {"readings": read(json.loads(line))}
        except Exception as e:      # noqa: BLE001  (said to dig-a, which stops the worker)
            res = {"error": f"{type(e).__name__}: {e}"}
        print(json.dumps(res, ensure_ascii=False), file=out, flush=True)
    out.flush()
    os._exit(0)             # dig-a waits for this process to be gone before it gives the GPU to the next: leave at once


if __name__ == "__main__":
    main(sys.argv)
