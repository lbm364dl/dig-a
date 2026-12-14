"""Training pipeline for DigaCellNet (runs on Vertex AI A100 or local GPU).

Trains an independent ConvNeXt-2D + 6-layer Transformer Decoder + Aux CTC
historical cell recognizer on 200k+ verified cell crops with:
- Heavy hard-negative & footnote-key oversampling (4x weight!)
- Physics-based crop degradations (stray vertical/horizontal table rules,
  broken/heavy ink, micro-skew, phone shadows, blur, JPEG blocking)
- Label-smoothed autoregressive cross-entropy + auxiliary CTC + category loss
- Post-training temperature scaling calibration on held-out validation books!
"""
from __future__ import annotations

import argparse
from contextlib import nullcontext
import json
import math
from pathlib import Path
import random
import subprocess
import time
from typing import Any, Sequence

import numpy as np
from PIL import Image
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler

from .cell_ocr import (
    BOS_ID,
    CATEGORIES,
    CellTokenizer,
    DEFAULT_CHARS,
    EOS_ID,
    DigaCellNet,
    PAD_ID,
    preprocess_cell_image,
)
from .degrade import degrade_cell
from .diga_bridge import _gpu_lock
from .metrics import cer, expected_calibration_error, norm_figure_canonical


def _border_paper_color(img: Image.Image) -> tuple[int, int, int]:
    """Estimate bright paper RGB from the crop border (75th percentile avoids dark rules)."""
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    h, w = arr.shape[:2]
    if h == 0 or w == 0:
        return (245, 243, 238)
    strips = [
        arr[: min(2, h), :, :].reshape(-1, 3),
        arr[max(0, h - 2) :, :, :].reshape(-1, 3),
        arr[:, : min(2, w), :].reshape(-1, 3),
        arr[:, max(0, w - 2) :, :].reshape(-1, 3),
    ]
    border = np.concatenate(strips, axis=0)
    rgb = np.percentile(border, 75, axis=0)
    return (int(np.clip(rgb[0], 180, 255)), int(np.clip(rgb[1], 175, 255)), int(np.clip(rgb[2], 165, 255)))


def _augment_cell_box(
    img: Image.Image,
    rng: random.Random | None = None,
    *,
    outward_prob: float = 0.25,
    inward_prob: float = 0.70,
) -> Image.Image:
    """Outward loose-box paper padding (25%) or inward tight-crop jitter.

    Simulates imperfect neural boxes (10-35% vertical expansion + modest horizontal
    expansion, occasionally catching an adjacent vertical table rule) as well as
    slightly tight crops.
    """
    r = rng if rng is not None else random
    w, h = img.size
    if w < 4 or h < 4:
        return img

    if r.random() < outward_prob:
        # 10-35% height expansion + 5-25% width expansion with matched paper tone
        tot_dy = max(2, int(round(h * r.uniform(0.10, 0.35))))
        tot_dx = max(1, int(round(w * r.uniform(0.05, 0.25))))
        pad_top = int(round(tot_dy * r.uniform(0.20, 0.80)))
        pad_bot = max(0, tot_dy - pad_top)
        pad_left = int(round(tot_dx * r.uniform(0.20, 0.80)))
        pad_right = max(0, tot_dx - pad_left)
        bg = _border_paper_color(img)
        nw, nh = w + pad_left + pad_right, h + pad_top + pad_bot
        canvas = Image.new("RGB", (nw, nh), bg)
        canvas.paste(img, (pad_left, pad_top))

        # Occasionally inject a vertical column rule in the newly exposed outer margin
        if r.random() < 0.30 and (pad_left >= 2 or pad_right >= 2):
            arr = np.array(canvas, dtype=np.uint8)
            rule_val = r.randint(25, 110)
            thick = r.randint(1, 2)
            if pad_left >= 2 and (pad_right < 2 or r.random() < 0.5):
                rx = r.randint(0, max(0, pad_left - thick))
            else:
                rx = max(0, nw - pad_right + r.randint(0, max(0, pad_right - thick)))
            arr[:, rx : min(nw, rx + thick)] = np.minimum(arr[:, rx : min(nw, rx + thick)], rule_val)
            canvas = Image.fromarray(arr)
        return canvas

    if r.random() < inward_prob:
        dx0 = r.randint(0, max(0, int(w * 0.05)))
        dx1 = r.randint(0, max(0, int(w * 0.05)))
        dy0 = r.randint(0, max(0, int(h * 0.08)))
        dy1 = r.randint(0, max(0, int(h * 0.08)))
        if w - dx0 - dx1 >= 8 and h - dy0 - dy1 >= 8:
            return img.crop((dx0, dy0, w - dx1, h - dy1))

    return img


class _CellCropDataset(Dataset):
    def __init__(
        self,
        split_dir: Path,
        tokenizer: CellTokenizer,
        img_h: int = 64,
        img_w: int = 384,
        is_train: bool = True,
        degrade_prob: float = 0.70,
        eval_severity: str = "clean",
    ):
        self.root = split_dir
        self.tok = tokenizer
        self.img_h = img_h
        self.img_w = img_w
        self.is_train = is_train
        self.degrade_prob = degrade_prob
        self.eval_severity = eval_severity
        self.records = [
            json.loads(ln)
            for ln in (split_dir / "manifest.jsonl").read_text().splitlines()
            if ln.strip()
        ]
        self.cat_to_idx = {c: i for i, c in enumerate(CATEGORIES)}

    def __len__(self) -> int:
        return len(self.records)

    def sample_weights(self) -> list[float]:
        w: list[float] = []
        for r in self.records:
            text = str(r.get("text") or "")
            is_hard = bool(r.get("is_hard"))
            is_key = bool(r.get("is_key"))
            is_ditto = bool(r.get("is_ditto")) or text.strip() == "»"
            wt = 0.0
            if is_hard:
                wt = max(wt, 3.5)
            if is_key:
                key_style = r.get("key_style")
                is_non_caret = (key_style == "non_caret") or (key_style is None and "^" not in text)
                wt = max(wt, 5.0 if is_non_caret else 2.5)
            if is_ditto:
                wt = max(wt, 4.0)
            if wt > 0.0:
                w.append(wt)
            elif r.get("category") in ("blank", "dash"):
                w.append(0.7)
            else:
                w.append(1.0)
        return w

    def __getitem__(self, idx: int) -> dict:
        r = self.records[idx]
        img = Image.open(self.root / r["image"]).convert("RGB")

        # Outward loose-box paper padding (25%) or inward crop jitter for neural-box robustness
        if self.is_train:
            img = _augment_cell_box(img)

        if self.is_train:
            if random.random() < self.degrade_prob:
                sev = random.choices(
                    ["mild", "moderate", "phone_photo", "extreme"],
                    weights=[0.20, 0.30, 0.35, 0.15],
                )[0]
                img = degrade_cell(img, severity=sev)
        elif self.eval_severity != "clean":
            img = degrade_cell(img, severity=self.eval_severity, seed=idx * 31 + 7)

        arr = preprocess_cell_image(img, self.img_h, self.img_w)
        x = torch.from_numpy(arr).permute(2, 0, 1)
        ids = self.tok.encode(r["text"], max_len=72)
        ctc_ids = self.tok.encode_ctc(r["text"], max_len=44)
        cat_idx = self.cat_to_idx.get(r.get("category", "fig"), 0)
        return {
            "image": x,
            "ids": ids,
            "ctc_ids": ctc_ids,
            "cat": cat_idx,
            "text": r["text"],
            "category": r.get("category", "fig"),
        }


def _collate(batch: list[dict]) -> dict:
    imgs = torch.stack([b["image"] for b in batch], dim=0)
    max_t = max(len(b["ids"]) for b in batch)
    tgt = torch.full((len(batch), max_t), PAD_ID, dtype=torch.long)
    for i, b in enumerate(batch):
        ids = b["ids"]
        tgt[i, : len(ids)] = torch.tensor(ids, dtype=torch.long)
    cats = torch.tensor([b["cat"] for b in batch], dtype=torch.long)

    # Flatten CTC targets for non-empty strings
    ctc_tgts = []
    ctc_lens = []
    for b in batch:
        c = b["ctc_ids"]
        ctc_tgts.extend(c)
        ctc_lens.append(len(c))
    ctc_t = torch.tensor(ctc_tgts, dtype=torch.long) if ctc_tgts else torch.zeros(0, dtype=torch.long)
    ctc_l = torch.tensor(ctc_lens, dtype=torch.long)

    return {
        "image": imgs,
        "tgt_in": tgt[:, :-1],
        "tgt_out": tgt[:, 1:],
        "cats": cats,
        "ctc_targets": ctc_t,
        "ctc_lengths": ctc_l,
        "texts": [b["text"] for b in batch],
        "categories": [b["category"] for b in batch],
    }


@torch.inference_mode()
def evaluate_split(
    model: DigaCellNet,
    tok: CellTokenizer,
    loader: DataLoader,
    device: torch.device,
    max_batches: int | None = None,
) -> dict[str, float]:
    model.eval()
    n = 0
    exact = 0
    canon = 0
    cer_sum = 0.0
    key_n = 0
    key_exact = 0
    probs_all = []
    corr_all = []

    use_amp = device.type == "cuda"
    for b_idx, batch in enumerate(loader):
        if max_batches is not None and b_idx >= max_batches:
            break
        imgs = batch["image"].to(device, non_blocking=True)
        with torch.autocast(device_type=device.type, dtype=torch.bfloat16, enabled=use_amp):
            ids_b, probs_b, _, cat_p = model.greedy_decode_batch(imgs, max_steps=64)
        cat_np = cat_p.cpu().numpy()
        for i, gt in enumerate(batch["texts"]):
            pred = tok.decode(ids_b[i]).strip()
            gt_s = gt.strip()
            is_ex = pred == gt_s
            is_ca = norm_figure_canonical(pred) == norm_figure_canonical(gt_s)
            n += 1
            exact += int(is_ex)
            canon += int(is_ca)
            cer_sum += cer(pred, gt_s)
            if batch["categories"][i] == "key":
                key_n += 1
                key_exact += int(is_ex)
            cp = probs_b[i]
            conf = math.exp(sum(math.log(max(1e-6, p)) for p in cp) / len(cp)) if cp else float(cat_np[i, 2])
            probs_all.append(conf)
            corr_all.append(1.0 if is_ex else 0.0)

    ece = expected_calibration_error(np.array(probs_all), np.array(corr_all))
    return {
        "n": n,
        "exact_acc": round(exact / max(1, n), 5),
        "canon_acc": round(canon / max(1, n), 5),
        "cer": round(cer_sum / max(1, n), 5),
        "key_exact_acc": round(key_exact / max(1, key_n), 5),
        "ece": round(ece, 5),
    }


def calibrate_temperature(
    model: DigaCellNet,
    loaders: DataLoader | Sequence[DataLoader],
    device: torch.device,
    max_batches: int | None = None,
) -> float:
    """Fit post-hoc temperature scaling across full held-out validation logits to minimize NLL."""
    loader_list = [loaders] if isinstance(loaders, DataLoader) else list(loaders)
    model.eval()
    logits_list = []
    targets_list = []
    use_amp = device.type == "cuda"
    with torch.inference_mode():
        for loader in loader_list:
            for b_idx, batch in enumerate(loader):
                if max_batches is not None and b_idx >= max_batches:
                    break
                imgs = batch["image"].to(device, non_blocking=True)
                tin = batch["tgt_in"].to(device, non_blocking=True)
                tout = batch["tgt_out"].to(device, non_blocking=True)
                with torch.autocast(device_type=device.type, dtype=torch.bfloat16, enabled=use_amp):
                    logits, _, _ = model(imgs, tin)
                mask = tout != PAD_ID
                logits_list.append(logits.float()[mask].cpu())
                targets_list.append(tout[mask].cpu())

    if not logits_list:
        return float(model.temperature.item())

    all_logits = torch.cat(logits_list, dim=0)
    all_targets = torch.cat(targets_list, dim=0)
    best_t, best_nll = 1.0, float("inf")
    for t in np.linspace(0.5, 2.2, 35):
        nll = F.cross_entropy(all_logits / float(t), all_targets).item()
        if nll < best_nll:
            best_nll, best_t = nll, float(t)
    model.temperature.fill_(best_t)
    print(
        f"Calibrated temperature T={best_t:.3f} on {len(all_targets)} val tokens (NLL={best_nll:.4f})",
        flush=True,
    )
    return best_t


def resolve_lr(args: argparse.Namespace) -> tuple[float, float]:
    """Return (head_lr, backbone_lr), honoring --finetune defaults unless --lr is explicit."""
    if args.lr is not None:
        return float(args.lr), float(args.lr) * 0.3
    if args.finetune:
        return 1e-4, 3e-5
    return 6e-4, 6e-4 * 0.3


def _sync_gcs(out_dir: Path, gcs_out: str | None) -> None:
    if not gcs_out:
        return
    subprocess.run(
        ["gsutil", "-m", "-q", "rsync", "-r", str(out_dir), gcs_out.rstrip("/")],
        check=False,
    )


def _configure_cuda_perf() -> None:
    """Enable TF32 tensor-core math and cuDNN autotuning."""
    if hasattr(torch.backends, "cuda") and hasattr(torch.backends.cuda, "matmul"):
        torch.backends.cuda.matmul.allow_tf32 = True
    if hasattr(torch.backends, "cudnn"):
        torch.backends.cudnn.allow_tf32 = True
        torch.backends.cudnn.benchmark = True
    if hasattr(torch, "set_float32_matmul_precision"):
        torch.set_float32_matmul_precision("high")


def _build_adamw(
    params: Any,
    *,
    device: torch.device,
    **kwargs: Any,
) -> torch.optim.AdamW:
    """Construct AdamW with fused CUDA kernels when supported."""
    if device.type == "cuda":
        try:
            return torch.optim.AdamW(params, fused=True, **kwargs)
        except (TypeError, RuntimeError):
            pass
    return torch.optim.AdamW(params, **kwargs)


def _train_impl(args: argparse.Namespace) -> None:
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cuda":
        _configure_cuda_perf()
    args.out.mkdir(parents=True, exist_ok=True)
    tok = CellTokenizer(DEFAULT_CHARS)

    resuming = bool(args.resume and (args.out / "last.pt").exists())
    init_ckpt = None
    if not resuming and args.init_from is not None:
        init_path = Path(args.init_from)
        if not init_path.exists():
            raise FileNotFoundError(f"--init-from checkpoint not found: {init_path}")
        init_ckpt = torch.load(init_path, map_location="cpu", weights_only=True)
        init_cfg = init_ckpt.get("config") or {}
        if init_cfg.get("chars") != tok.chars:
            raise ValueError(
                f"Tokenizer chars mismatch in --init-from {init_path}: "
                f"expected len={len(tok.chars)}, got len={len(init_cfg.get('chars') or '')}"
            )

    train_ds = _CellCropDataset(
        args.data / "train", tok, img_h=args.img_h, img_w=args.img_w, is_train=True, degrade_prob=0.70
    )
    val_clean_ds = _CellCropDataset(
        args.data / "val", tok, img_h=args.img_h, img_w=args.img_w, is_train=False, eval_severity="clean"
    )
    val_phone_ds = _CellCropDataset(
        args.data / "val", tok, img_h=args.img_h, img_w=args.img_w, is_train=False, eval_severity="phone_photo"
    )
    head_lr, bb_lr = resolve_lr(args)
    grad_accum = max(1, int(args.grad_accum))
    print(
        f"DigaCellNet: train={len(train_ds)} val={len(val_clean_ds)} vocab={tok.vocab_size} "
        f"head_lr={head_lr:.2e} bb_lr={bb_lr:.2e} grad_accum={grad_accum} device={device}",
        flush=True,
    )

    weights = train_ds.sample_weights()
    n_samples_epoch = min(len(train_ds), args.samples_per_epoch)
    sampler = WeightedRandomSampler(weights, num_samples=n_samples_epoch, replacement=True)

    val_workers = max(2, args.workers // 2) if args.workers > 0 else 0
    train_loader_kw: dict[str, Any] = {}
    if args.workers > 0:
        train_loader_kw["prefetch_factor"] = 2
    val_loader_kw: dict[str, Any] = {}
    if val_workers > 0:
        val_loader_kw["persistent_workers"] = True
        val_loader_kw["prefetch_factor"] = 2
    train_loader = DataLoader(
        train_ds, batch_size=args.batch_size, sampler=sampler, collate_fn=_collate,
        num_workers=args.workers, pin_memory=device.type == "cuda",
        drop_last=n_samples_epoch >= args.batch_size, persistent_workers=args.workers > 0,
        **train_loader_kw,
    )
    val_clean_loader = DataLoader(
        val_clean_ds, batch_size=args.batch_size, shuffle=False, collate_fn=_collate,
        num_workers=val_workers, pin_memory=device.type == "cuda",
        **val_loader_kw,
    )
    val_phone_loader = DataLoader(
        val_phone_ds, batch_size=args.batch_size, shuffle=False, collate_fn=_collate,
        num_workers=val_workers, pin_memory=device.type == "cuda",
        **val_loader_kw,
    )

    cfg = {
        "chars": tok.chars,
        "backbone": args.backbone,
        "d_model": args.d_model,
        "dec_layers": args.dec_layers,
        "nhead": args.nhead,
        "max_len": 76,
        "img_h": args.img_h,
        "img_w": args.img_w,
    }
    use_pretrained = (init_ckpt is None) and (not resuming)
    model = DigaCellNet(
        vocab_size=tok.vocab_size,
        backbone_name=args.backbone,
        d_model=args.d_model,
        dec_layers=args.dec_layers,
        nhead=args.nhead,
        max_len=76,
        pretrained=use_pretrained,
        img_h=args.img_h,
        img_w=args.img_w,
    ).to(device)
    print(f"DigaCellNet params: {sum(p.numel() for p in model.parameters()) / 1e6:.2f}M", flush=True)

    # Lower LR for pretrained ConvNeXt backbone, higher LR for decoder/heads
    bb_params = list(model.backbone.parameters())
    bb_ids = {id(p) for p in bb_params}
    head_params = [p for p in model.parameters() if id(p) not in bb_ids]
    opt = _build_adamw(
        [
            {"params": bb_params, "lr": bb_lr},
            {"params": head_params, "lr": head_lr},
        ],
        device=device,
        weight_decay=1e-2,
    )
    updates_per_epoch = max(1, math.ceil(len(train_loader) / grad_accum))
    total_steps = max(1, args.epochs * updates_per_epoch)
    warmup = min(500, max(50, total_steps // 12))

    def lr_fn(step: int) -> float:
        if step < warmup:
            return float(step + 1) / float(warmup)
        prog = (step - warmup) / max(1, total_steps - warmup)
        return 0.02 + 0.98 * 0.5 * (1.0 + math.cos(math.pi * prog))

    sched = torch.optim.lr_scheduler.LambdaLR(opt, lr_fn)
    ctc_loss_fn = nn.CTCLoss(blank=0, zero_infinity=True)
    use_amp = device.type == "cuda"

    best_score = -1.0
    history: list[dict] = []
    start_epoch = 1

    if resuming:
        print(f"Resuming DigaCellNet from {args.out / 'last.pt'}", flush=True)
        prev = torch.load(args.out / "last.pt", map_location=device, weights_only=True)
        model.load_state_dict(prev["model"])
        if "optimizer" in prev:
            opt.load_state_dict(prev["optimizer"])
        if "scheduler" in prev:
            sched.load_state_dict(prev["scheduler"])
        prev_epoch = int(prev.get("epoch") or (prev.get("metrics") or {}).get("epoch") or 0)
        start_epoch = prev_epoch + 1
        if (args.out / "history.json").exists():
            try:
                history = json.loads((args.out / "history.json").read_text())
            except Exception:
                history = []
        if (args.out / "best.pt").exists():
            bm = torch.load(args.out / "best.pt", map_location="cpu", weights_only=True).get("metrics", {})
            best_score = float(bm.get("combined", -1.0))
        else:
            torch.save({"model": model.state_dict(), "config": cfg, "metrics": prev.get("metrics", {})}, args.out / "best.pt")
    elif init_ckpt is not None:
        print(f"Warm-starting DigaCellNet from {args.init_from} (epoch reset to 1)", flush=True)
        model.load_state_dict(init_ckpt["model"])
        init_clean = evaluate_split(model, tok, val_clean_loader, device)
        init_phone = evaluate_split(model, tok, val_phone_loader, device)
        best_score = 0.5 * init_clean["exact_acc"] + 0.5 * init_phone["exact_acc"]
        init_rec = {
            "epoch": 0,
            "train_loss": None,
            "val_clean": init_clean,
            "val_phone": init_phone,
            "combined": round(best_score, 5),
            "sec": 0.0,
            "init_from": str(args.init_from),
        }
        history.append(init_rec)
        print(
            f"[init eval] clean_acc={init_clean['exact_acc']:.4f} (canon={init_clean['canon_acc']:.4f}, "
            f"key={init_clean['key_exact_acc']:.4f}) phone_acc={init_phone['exact_acc']:.4f} "
            f"(canon={init_phone['canon_acc']:.4f}) combined={best_score:.5f}",
            flush=True,
        )
        # Seed fallback best.pt so training never crashes if no epoch strictly beats initial checkpoint
        torch.save({"model": model.state_dict(), "config": cfg, "metrics": init_rec}, args.out / "best.pt")
        (args.out / "history.json").write_text(json.dumps(history, indent=2))

    for epoch in range(start_epoch, args.epochs + 1):
        model.train()
        t0 = time.time()
        loss_sum = 0.0
        n_b = 0
        accum = 0
        opt.zero_grad(set_to_none=True)
        for batch in train_loader:
            imgs = batch["image"].to(device, non_blocking=True)
            tin = batch["tgt_in"].to(device, non_blocking=True)
            tout = batch["tgt_out"].to(device, non_blocking=True)
            cats = batch["cats"].to(device, non_blocking=True)

            with torch.autocast(device_type=device.type, dtype=torch.bfloat16, enabled=use_amp):
                logits, ctc_logits, cat_logits = model(imgs, tin)
                ce_l = F.cross_entropy(
                    logits.reshape(-1, logits.shape[-1]),
                    tout.reshape(-1),
                    ignore_index=PAD_ID,
                    label_smoothing=0.04,
                )
                cat_l = F.cross_entropy(cat_logits, cats)
                # Auxiliary CTC loss on non-empty items
                ctc_lens = batch["ctc_lengths"]
                valid_mask = ctc_lens > 0
                if valid_mask.any():
                    log_probs = F.log_softmax(ctc_logits[valid_mask].float(), dim=-1).permute(1, 0, 2)
                    in_lens = torch.full((log_probs.shape[1],), log_probs.shape[0], dtype=torch.long)
                    tgt_lens = ctc_lens[valid_mask]
                    ctc_l = ctc_loss_fn(log_probs, batch["ctc_targets"], in_lens, tgt_lens)
                else:
                    ctc_l = logits.new_tensor(0.0)
                loss = ce_l + 0.15 * ctc_l + 0.10 * cat_l

            (loss / grad_accum).backward()
            loss_sum += loss.item()
            n_b += 1
            accum += 1

            if accum >= grad_accum:
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step()
                sched.step()
                opt.zero_grad(set_to_none=True)
                accum = 0

        if accum > 0:
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad(set_to_none=True)

        # Evaluate on FULL validation split (all batches, both val books, both clean and phone!)
        val_clean = evaluate_split(model, tok, val_clean_loader, device)
        val_phone = evaluate_split(model, tok, val_phone_loader, device)
        score = 0.5 * val_clean["exact_acc"] + 0.5 * val_phone["exact_acc"]
        dt = time.time() - t0
        rec = {
            "epoch": epoch,
            "train_loss": round(loss_sum / max(1, n_b), 4),
            "val_clean": val_clean,
            "val_phone": val_phone,
            "combined": round(score, 5),
            "sec": round(dt, 1),
        }
        history.append(rec)
        print(
            f"[epoch {epoch:02d}/{args.epochs}] loss={rec['train_loss']:.4f} "
            f"clean_acc={val_clean['exact_acc']:.4f} (canon={val_clean['canon_acc']:.4f}, key={val_clean['key_exact_acc']:.4f}) "
            f"phone_acc={val_phone['exact_acc']:.4f} (canon={val_phone['canon_acc']:.4f}) ({dt:.1f}s)",
            flush=True,
        )

        if score > best_score:
            best_score = score
            torch.save({"model": model.state_dict(), "config": cfg, "metrics": rec}, args.out / "best.pt")

        if epoch % 3 == 0 or epoch == args.epochs:
            torch.save(
                {
                    "model": model.state_dict(),
                    "optimizer": opt.state_dict(),
                    "scheduler": sched.state_dict(),
                    "epoch": epoch,
                    "config": cfg,
                    "metrics": rec,
                },
                args.out / "last.pt",
            )
            (args.out / "history.json").write_text(json.dumps(history, indent=2))
            _sync_gcs(args.out, args.gcs_out)

    # Guarantee best.pt exists even if epochs == 0
    if not (args.out / "best.pt").exists():
        torch.save({"model": model.state_dict(), "config": cfg, "metrics": {}}, args.out / "best.pt")

    # Reload best weights, fit temperature scaling on FULL val split (clean + phone), and re-save!
    best_state = torch.load(args.out / "best.pt", map_location=device, weights_only=True)
    model.load_state_dict(best_state["model"])
    t_opt = calibrate_temperature(model, [val_clean_loader, val_phone_loader], device)
    final_clean = evaluate_split(model, tok, val_clean_loader, device)
    final_phone = evaluate_split(model, tok, val_phone_loader, device)
    best_state["model"] = model.state_dict()
    best_state["temperature"] = t_opt
    best_state["final_val_clean"] = final_clean
    best_state["final_val_phone"] = final_phone
    torch.save(best_state, args.out / "best.pt")
    (args.out / "history.json").write_text(json.dumps(history, indent=2))
    _sync_gcs(args.out, args.gcs_out)
    print(f"FINAL CALIBRATED VAL: clean={final_clean} phone={final_phone}", flush=True)


def train(args: argparse.Namespace) -> None:
    lock_ctx = nullcontext() if getattr(args, "no_gpu_lock", False) else _gpu_lock("train_cell")
    with lock_ctx:
        _train_impl(args)


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--init-from", type=Path, default=None)
    ap.add_argument("--backbone", type=str, default="convnext_small.fb_in22k_ft_in1k_384")
    ap.add_argument("--d-model", type=int, default=384)
    ap.add_argument("--dec-layers", type=int, default=6)
    ap.add_argument("--nhead", type=int, default=6)
    ap.add_argument("--img-h", type=int, default=64)
    ap.add_argument("--img-w", type=int, default=384)
    ap.add_argument("--epochs", type=int, default=18)
    ap.add_argument("--samples-per-epoch", type=int, default=96000)
    ap.add_argument("--batch-size", type=int, default=96)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--lr", type=float, default=None)
    ap.add_argument("--finetune", action="store_true")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--gcs-out", type=str, default=None)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--no-gpu-lock", action="store_true")
    return ap


if __name__ == "__main__":
    train(build_arg_parser().parse_args())
