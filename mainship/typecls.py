"""Drone-type classifier, run with ONNX Runtime (MIT licence, no PyTorch needed at the site).
Trained in the notebook (tools/train_typecls.py: torchvision MobileNetV3, BSD-3) and exported as
    cls_types.onnx  +  cls_types.json  {"classes": [...], "size": 96, "mean": [...], "std": [...]}
Input crops come from detect.crop(): square BGR uint8 around each detection."""
import json, os
import numpy as np
import cv2

class TypeClassifier:
    def __init__(self, onnx_path, meta_path=None):
        import onnxruntime as ort
        meta_path = meta_path or os.path.splitext(onnx_path)[0] + ".json"
        meta = json.load(open(meta_path, encoding="utf-8"))
        self.classes = list(meta["classes"]); self.size = int(meta.get("size", 96))
        self.mean = np.array(meta.get("mean", [0.485, 0.456, 0.406]), np.float32).reshape(1, 3, 1, 1)
        self.std = np.array(meta.get("std", [0.229, 0.224, 0.225]), np.float32).reshape(1, 3, 1, 1)
        self.sess = ort.InferenceSession(onnx_path, providers=ort.get_available_providers())
        self.inp = self.sess.get_inputs()[0].name

    def prep(self, crops):
        x = np.stack([cv2.resize(c, (self.size, self.size), interpolation=cv2.INTER_LINEAR)[..., ::-1] for c in crops]).astype(np.float32) / 255.0
        return (x.transpose(0, 3, 1, 2) - self.mean) / self.std

    def predict(self, crops):
        """crops: list of BGR uint8 images -> (N, C) probabilities."""
        if not len(crops): return np.zeros((0, len(self.classes)), np.float32)
        logits = self.sess.run(None, {self.inp: self.prep(crops).astype(np.float32)})[0]
        e = np.exp(logits - logits.max(1, keepdims=True))
        return e / e.sum(1, keepdims=True)
