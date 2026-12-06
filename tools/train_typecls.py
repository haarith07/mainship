"""Train the drone-type classifier on crops/{train,val}/<class>/*.jpg and export ONNX.
    python train_typecls.py --data crops --epochs 20 --out models/cls_types
-> models/cls_types.onnx + models/cls_types.json (+ per-class validation accuracy printed).
Backbone: torchvision MobileNetV3-Large (BSD-3), ImageNet-pretrained. No Ultralytics."""
import argparse, json, os, time
import numpy as np
import torch, torch.nn as nn
from torch.utils.data import DataLoader, WeightedRandomSampler
from torchvision import datasets, models, transforms as T

MEAN, STD = [0.485, 0.456, 0.406], [0.229, 0.224, 0.225]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="crops"); ap.add_argument("--out", default="models/cls_types")
    ap.add_argument("--epochs", type=int, default=20); ap.add_argument("--size", type=int, default=96)
    ap.add_argument("--batch", type=int, default=128); ap.add_argument("--lr", type=float, default=1e-3)
    a = ap.parse_args(); dev = "cuda" if torch.cuda.is_available() else "cpu"
    tr = T.Compose([T.Resize((a.size, a.size)), T.RandomHorizontalFlip(), T.RandomRotation(15),
                    T.ColorJitter(0.4, 0.4, 0.3, 0.02), T.RandomApply([T.GaussianBlur(3, (0.1, 1.2))], p=0.3),
                    T.ToTensor(), T.Normalize(MEAN, STD)])
    te = T.Compose([T.Resize((a.size, a.size)), T.ToTensor(), T.Normalize(MEAN, STD)])
    dtr = datasets.ImageFolder(os.path.join(a.data, "train"), tr); dva = datasets.ImageFolder(os.path.join(a.data, "val"), te)
    assert dtr.classes == dva.classes, (dtr.classes, dva.classes)
    counts = np.bincount([y for _, y in dtr.samples], minlength=len(dtr.classes))
    w = (1.0 / np.maximum(counts, 1))[[y for _, y in dtr.samples]]          # balance rare types
    ltr = DataLoader(dtr, a.batch, sampler=WeightedRandomSampler(w, len(w)), num_workers=4, pin_memory=True)
    lva = DataLoader(dva, a.batch, num_workers=4)
    m = models.mobilenet_v3_large(weights=models.MobileNet_V3_Large_Weights.IMAGENET1K_V2)
    m.classifier[-1] = nn.Linear(m.classifier[-1].in_features, len(dtr.classes)); m = m.to(dev)
    opt = torch.optim.AdamW(m.parameters(), a.lr, weight_decay=1e-4)
    sch = torch.optim.lr_scheduler.OneCycleLR(opt, a.lr, total_steps=a.epochs * len(ltr))
    lossf = nn.CrossEntropyLoss(label_smoothing=0.05); best, best_state = -1.0, None
    for ep in range(a.epochs):
        m.train(); t0 = time.time()
        for x, y in ltr:
            x, y = x.to(dev, non_blocking=True), y.to(dev, non_blocking=True)
            opt.zero_grad(); loss = lossf(m(x), y); loss.backward(); opt.step(); sch.step()
        acc, per = evaluate(m, lva, dev, len(dtr.classes))
        print(f"epoch {ep + 1}/{a.epochs}  loss {loss.item():.3f}  val acc {acc:.3f}  ({time.time() - t0:.0f}s)")
        if acc > best: best, best_state = acc, {k: v.detach().cpu().clone() for k, v in m.state_dict().items()}
    m.load_state_dict(best_state); acc, per = evaluate(m, lva, dev, len(dtr.classes))
    print(f"\nbest val accuracy {acc:.3f}")
    for c, (ok, n) in zip(dtr.classes, per): print(f"  {c:20s} {100 * ok / max(n, 1):5.1f}%  (n={n})")
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True); m.eval().cpu()
    torch.save(dict(state_dict=m.state_dict(), classes=dtr.classes, size=a.size), a.out + ".pt")   # saved first: an export error never loses the training
    # dynamo=False: the classic exporter needs only `onnx` (torch>=2.9 defaults to the dynamo exporter, which also needs onnxscript)
    torch.onnx.export(m, torch.zeros(1, 3, a.size, a.size), a.out + ".onnx", input_names=["x"], output_names=["logits"],
                      dynamic_axes={"x": {0: "n"}, "logits": {0: "n"}}, opset_version=17, dynamo=False)
    json.dump(dict(classes=dtr.classes, size=a.size, mean=MEAN, std=STD, val_acc=round(acc, 4)), open(a.out + ".json", "w"), indent=1)
    print("saved", a.out + ".onnx", a.out + ".json")

@torch.no_grad()
def evaluate(m, loader, dev, k):
    m.eval(); ok = np.zeros(k, int); n = np.zeros(k, int)
    for x, y in loader:
        p = m(x.to(dev)).argmax(1).cpu().numpy(); y = y.numpy()
        for c in range(k): n[c] += (y == c).sum(); ok[c] += ((y == c) & (p == c)).sum()
    return ok.sum() / max(n.sum(), 1), list(zip(ok, n))

if __name__ == "__main__": main()
