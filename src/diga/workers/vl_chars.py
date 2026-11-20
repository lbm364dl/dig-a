"""R113: PaddleOCR-VL on crops, keeping what it was sure of. Run in an interpreter with torch and transformers >= 5 (dig-a finds one:
charconf.python()); the model is the HF copy PaddleX keeps (~/.paddlex/official_models/PaddleOCR-VL-1.6).

    python vl_chars.py MODEL_DIR PROMPT < images.json > readings.json

images.json: a list of image paths. readings.json: one per image, {"text", "tokens": [[token, p, [[alternative, p], ...]], ...]},
greedy decoding; `p` is the probability the model gave the token it wrote, the alternatives are the next four it weighed at that
step. Digits are one token each in this model's vocabulary, so a digit's probability is the model's own certainty of that digit."""
import json
import os
import sys


def main(argv):
    model_dir, prompt = os.path.expanduser(argv[1]), argv[2]
    paths = json.load(sys.stdin)
    import torch
    from PIL import Image
    from transformers import AutoModelForImageTextToText, AutoProcessor
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    model = AutoModelForImageTextToText.from_pretrained(model_dir, dtype=torch.bfloat16 if dev == "cuda" else torch.float32).to(dev).eval()
    proc = AutoProcessor.from_pretrained(model_dir)
    eos = proc.tokenizer.eos_token_id
    out = []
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
        out.append({"text": "".join(t[0] for t in toks), "tokens": toks})
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv)
