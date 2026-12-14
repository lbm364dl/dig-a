"""Training pipeline for DigaRestoreNet (runs on Vertex AI A100 or local GPU).

Trains on real archival scan patches paired on-the-fly with physics-based
bad phone-photo & historical degradations (shadows, uneven lighting, donor
reverse-side bleed-through, yellowing, foxing, faded/broken ink, defocus &
motion blur, CMOS noise, JPEG blocking) plus 15% clean-identity samples.

Composite stroke-faithful loss:
    0.55 * Charbonnier L1 + 0.25 * (1 - SSIM) + 0.20 * Sobel-Gradient L1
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

import numpy as np
from PIL import Image
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset

from .degrade import degrade_page
from .restore import DigaRestoreNet

try:
    from .diga_bridge import _gpu_lock
except Exception:  # e.g. minimal Vertex AI container without pymupdf
    _gpu_lock = None  # type: ignore[assignment]


class _PatchDataset(Dataset):
    def __init__(self, split_dir: Path, crop_size: int = 384, is_train: bool = True):
        self.root = split_dir
        self.paths = [
            split_dir / ln.strip()
            for ln in (split_dir / "patches.txt").read_text().splitlines()
            if ln.strip()
        ]
        donor_dir = split_dir / "donors"
        self.donors = [
            np.array(Image.open(p).convert("RGB"))
            for p in sorted(donor_dir.glob("*.jpg"))[:40]
        ] if donor_dir.exists() else []
        self.crop_size = crop_size
        self.is_train = is_train

    def __len__(self) -> int:
        return len(self.paths)

    def __getitem__(self, idx: int) -> tuple[torch.Tensor, torch.Tensor]:
        img = Image.open(self.paths[idx]).convert("RGB")
        w, h = img.size
        cs = self.crop_size
        if self.is_train and w > cs and h > cs:
            x0 = random.randint(0, w - cs)
            y0 = random.randint(0, h - cs)
            img = img.crop((x0, y0, x0 + cs, y0 + cs))
            if random.random() < 0.5:
                img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        elif w != cs or h != cs:
            img = img.crop((0, 0, min(w, cs), min(h, cs)))
            if img.size != (cs, cs):
                img = img.resize((cs, cs), Image.Resampling.LANCZOS)

        seed = random.randint(1, 10_000_000) if self.is_train else (idx * 97 + 13)
        if self.is_train:
            r = random.random()
            if r < 0.14:
                sev = "clean"
            elif r < 0.32:
                sev = "mild"
            elif r < 0.62:
                sev = "moderate"
            elif r < 0.88:
                sev = "phone_photo"
            else:
                sev = "extreme"
        else:
            sev = "phone_photo" if (idx % 5 != 0) else "clean"

        donor = None
        if self.donors and sev != "clean":
            d = self.donors[seed % len(self.donors)]
            dh, dw = d.shape[:2]
            if dh >= cs and dw >= cs:
                dy = (seed // 7) % (dh - cs + 1)
                dx = (seed // 13) % (dw - cs + 1)
                donor = d[dy : dy + cs, dx : dx + cs]
            else:
                donor = d

        deg, _ = degrade_page(img, severity=sev, seed=seed, bleed_img=donor, allow_geometry=False)
        x = torch.from_numpy(np.array(deg, dtype=np.float32) / 255.0).permute(2, 0, 1)
        y = torch.from_numpy(np.array(img, dtype=np.float32) / 255.0).permute(2, 0, 1)
        return x, y


class _FaithfulRestoreLoss(nn.Module):
    def __init__(self):
        super().__init__()
        sx = torch.tensor([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=torch.float32)
        sy = sx.t()
        self.register_buffer("sobel", torch.stack([sx, sy], dim=0).unsqueeze(1))  # [2,1,3,3]

    def _ssim_loss(self, x: torch.Tensor, y: torch.Tensor) -> torch.Tensor:
        c1, c2 = 0.01**2, 0.03**2
        mu_x = F.avg_pool2d(x, 7, stride=1, padding=3)
        mu_y = F.avg_pool2d(y, 7, stride=1, padding=3)
        sig_x = F.avg_pool2d(x * x, 7, stride=1, padding=3) - mu_x * mu_x
        sig_y = F.avg_pool2d(y * y, 7, stride=1, padding=3) - mu_y * mu_y
        sig_xy = F.avg_pool2d(x * y, 7, stride=1, padding=3) - mu_x * mu_y
        ssim = ((2 * mu_x * mu_y + c1) * (2 * sig_xy + c2)) / (
            (mu_x * mu_x + mu_y * mu_y + c1) * (sig_x + sig_y + c2) + 1e-6
        )
        return (1.0 - ssim).mean()

    def _grad_loss(self, x: torch.Tensor, y: torch.Tensor) -> torch.Tensor:
        xg = x.mean(dim=1, keepdim=True)
        yg = y.mean(dim=1, keepdim=True)
        gx = F.conv2d(xg, self.sobel, padding=1)
        gy = F.conv2d(yg, self.sobel, padding=1)
        return F.l1_loss(gx, gy)

    def forward(self, pred: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
        charb = torch.sqrt((pred - target).pow(2) + 1e-6).mean()
        ssim_l = self._ssim_loss(pred, target)
        grad_l = self._grad_loss(pred, target)
        return 0.55 * charb + 0.25 * ssim_l + 0.20 * grad_l


def _psnr(pred: torch.Tensor, target: torch.Tensor) -> float:
    mse = (pred - target).pow(2).mean().item()
    return 40.0 if mse < 1e-8 else float(10.0 * math.log10(1.0 / mse))


def _evaluate(
    model: nn.Module,
    val_loader: DataLoader,
    crit: nn.Module,
    device: torch.device,
    use_amp: bool,
) -> tuple[float, float, float]:
    model.eval()
    psnr_in_acc = 0.0
    psnr_out_acc = 0.0
    val_loss = 0.0
    n_v = 0
    with torch.inference_mode():
        for x, y in val_loader:
            x, y = x.to(device, non_blocking=True), y.to(device, non_blocking=True)
            amp_ctx = torch.amp.autocast("cuda", dtype=torch.bfloat16) if use_amp else nullcontext()
            with amp_ctx:
                pred = model(x)
                vl = crit(pred.float(), y)
            val_loss += vl.item()
            psnr_in_acc += _psnr(x, y)
            psnr_out_acc += _psnr(pred.float(), y)
            n_v += 1
    denom = max(1, n_v)
    return val_loss / denom, psnr_in_acc / denom, psnr_out_acc / denom


def _train_impl(args: argparse.Namespace) -> None:
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    args.out.mkdir(parents=True, exist_ok=True)
    grad_accum = max(1, int(getattr(args, "grad_accum", 1)))
    train_ds = _PatchDataset(args.data / "train", crop_size=args.crop_size, is_train=True)
    val_ds = _PatchDataset(args.data / "val", crop_size=args.crop_size, is_train=False)
    print(
        f"DigaRestoreNet: train={len(train_ds)} val={len(val_ds)} device={device} "
        f"batch={args.batch_size} grad_accum={grad_accum}",
        flush=True,
    )

    pin_mem = device.type == "cuda"
    val_workers = 0 if args.workers == 0 else max(2, args.workers // 2)
    train_loader = DataLoader(
        train_ds,
        batch_size=args.batch_size,
        shuffle=True,
        num_workers=args.workers,
        pin_memory=pin_mem,
        drop_last=len(train_ds) >= args.batch_size,
        persistent_workers=args.workers > 0,
    )
    val_loader = DataLoader(
        val_ds,
        batch_size=args.batch_size,
        shuffle=False,
        num_workers=val_workers,
        pin_memory=pin_mem,
    )

    cfg: dict[str, object] = {
        "width": args.width,
        "enc_blocks": [2, 2, 4, 4],
        "middle_blocks": 4,
        "dec_blocks": [2, 2, 2, 2],
    }
    init_from = getattr(args, "init_from", None)
    init_ckpt = None
    if init_from is not None:
        init_path = Path(init_from)
        if not init_path.is_file():
            raise FileNotFoundError(f"--init-from checkpoint not found: {init_path}")
        init_ckpt = torch.load(init_path, map_location="cpu", weights_only=True)
        init_cfg = init_ckpt.get("config") or {}
        if init_cfg:
            cfg = {
                "width": int(init_cfg.get("width", args.width)),
                "enc_blocks": list(init_cfg.get("enc_blocks", [2, 2, 4, 4])),
                "middle_blocks": int(init_cfg.get("middle_blocks", 4)),
                "dec_blocks": list(init_cfg.get("dec_blocks", [2, 2, 2, 2])),
            }

    model = DigaRestoreNet(
        width=int(cfg["width"]),
        enc_blocks=tuple(cfg["enc_blocks"]),
        middle_blocks=int(cfg["middle_blocks"]),
        dec_blocks=tuple(cfg["dec_blocks"]),
    ).to(device)
    if init_ckpt is not None:
        model.load_state_dict(init_ckpt["model"])
        print(f"Warm-started DigaRestoreNet from {init_from}", flush=True)

    n_params = sum(p.numel() for p in model.parameters())
    print(f"Model parameters: {n_params / 1e6:.2f}M", flush=True)

    crit = _FaithfulRestoreLoss().to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4, betas=(0.9, 0.95))
    updates_per_epoch = max(1, math.ceil(len(train_loader) / grad_accum))
    total_steps = max(1, args.epochs * updates_per_epoch)
    warmup = min(300, max(1, total_steps // 15))

    def lr_fn(step: int) -> float:
        if step < warmup:
            return float(step + 1) / float(warmup)
        prog = (step - warmup) / max(1, total_steps - warmup)
        return 0.02 + 0.98 * 0.5 * (1.0 + math.cos(math.pi * prog))

    sched = torch.optim.lr_scheduler.LambdaLR(opt, lr_fn)
    use_amp = device.type == "cuda"
    best_psnr = -1.0
    history: list[dict[str, object]] = []
    step = 0

    if init_ckpt is not None:
        init_vl, init_pin, init_pout = _evaluate(model, val_loader, crit, device, use_amp)
        best_psnr = init_pout
        init_rec: dict[str, object] = {
            "epoch": 0,
            "train_loss": None,
            "val_loss": round(init_vl, 5),
            "val_psnr_in": round(init_pin, 2),
            "val_psnr_out": round(init_pout, 2),
            "psnr_gain": round(init_pout - init_pin, 2),
            "sec": 0.0,
            "init_from": str(init_from),
        }
        history.append(init_rec)
        print(f"[init  00/{args.epochs}] {init_rec}", flush=True)
        # Seed best.pt safely so training never crashes if no epoch beats initial PSNR
        torch.save({"model": model.state_dict(), "config": cfg, "metrics": init_rec}, args.out / "best.pt")
        (args.out / "history.json").write_text(json.dumps(history, indent=2))

    for epoch in range(1, args.epochs + 1):
        model.train()
        t0 = time.time()
        loss_acc = 0.0
        n_b = 0
        opt.zero_grad(set_to_none=True)
        for b_i, (x, y) in enumerate(train_loader, 1):
            x, y = x.to(device, non_blocking=True), y.to(device, non_blocking=True)
            amp_ctx = torch.amp.autocast("cuda", dtype=torch.bfloat16) if use_amp else nullcontext()
            with amp_ctx:
                pred = model(x)
                loss = crit(pred.float(), y) / grad_accum
            loss.backward()
            loss_acc += loss.item() * grad_accum
            n_b += 1
            if b_i % grad_accum == 0 or b_i == len(train_loader):
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step()
                sched.step()
                opt.zero_grad(set_to_none=True)
                step += 1

        val_loss, p_in, p_out = _evaluate(model, val_loader, crit, device, use_amp)
        dt = time.time() - t0
        rec = {
            "epoch": epoch,
            "train_loss": round(loss_acc / max(1, n_b), 5),
            "val_loss": round(val_loss, 5),
            "val_psnr_in": round(p_in, 2),
            "val_psnr_out": round(p_out, 2),
            "psnr_gain": round(p_out - p_in, 2),
            "sec": round(dt, 1),
        }
        history.append(rec)
        print(f"[epoch {epoch:02d}/{args.epochs}] {rec}", flush=True)

        if p_out > best_psnr:
            best_psnr = p_out
            torch.save({"model": model.state_dict(), "config": cfg, "metrics": rec}, args.out / "best.pt")

        if epoch % 5 == 0 or epoch == args.epochs:
            torch.save({"model": model.state_dict(), "config": cfg, "metrics": rec}, args.out / "last.pt")
            (args.out / "history.json").write_text(json.dumps(history, indent=2))
            if args.gcs_out:
                subprocess.run(
                    ["gsutil", "-m", "-q", "rsync", "-r", str(args.out), args.gcs_out.rstrip("/")],
                    check=False,
                )

    if not (args.out / "best.pt").exists():
        torch.save(
            {"model": model.state_dict(), "config": cfg, "metrics": history[-1] if history else {}},
            args.out / "best.pt",
        )
    (args.out / "history.json").write_text(json.dumps(history, indent=2))


def train(args: argparse.Namespace) -> None:
    if getattr(args, "no_gpu_lock", False) or _gpu_lock is None:
        lock_ctx = nullcontext()
    else:
        lock_ctx = _gpu_lock("train_restore")
    with lock_ctx:
        _train_impl(args)


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Train or fine-tune DigaRestoreNet.")
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--init-from",
        type=Path,
        default=None,
        help="Warm-start from an existing checkpoint (e.g. weights/diga_restore/best.pt) into a fresh --out dir.",
    )
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--batch-size", type=int, default=12)
    ap.add_argument("--grad-accum", type=int, default=1)
    ap.add_argument("--crop-size", type=int, default=384)
    ap.add_argument("--width", type=int, default=40)
    ap.add_argument("--lr", type=float, default=6e-4)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--gcs-out", type=str, default=None)
    ap.add_argument(
        "--no-gpu-lock",
        action="store_true",
        help="Skip local fair GPU queue lock (use on Vertex AI).",
    )
    return ap


if __name__ == "__main__":
    train(build_arg_parser().parse_args())
