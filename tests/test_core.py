import numpy as np
from mainship.geometry import Camera, triangulate, closest_approach, ray_angles
from mainship.detect import Detection, tiles, nms
from mainship.track import Tracker, analyse
from mainship.fusion import Fuser

C1 = Camera("cam1", (0, 0, 10), 60, 8, 40)
C2 = Camera("cam2", (800, -600, 10), 30, 8, 40)

def test_pixel_ray_roundtrip():
    p = np.array([1500.0, 900.0, 150.0]); u, v, z = C1.project(p)
    d = C1.pixel_to_ray(u, v); r = p - np.array(C1.pos); r /= np.linalg.norm(r)
    assert np.allclose(d, r, atol=1e-9)

def test_centre_pixel_points_where_camera_points():
    az, el = ray_angles(C1.pixel_to_ray(C1.width / 2, C1.height / 2))
    assert abs(az - 60) < 1e-6 and abs(el - 8) < 1e-6

def test_triangulate_two_cameras():
    p = np.array([1200.0, 1100.0, 220.0])
    rays = [(np.array(c.pos, float), c.pixel_to_ray(*c.project(p)[:2])) for c in (C1, C2)]
    assert np.linalg.norm(triangulate(rays) - p) < 1e-6
    mid, gap, t1, t2 = closest_approach(*rays[0], *rays[1]); assert gap < 1e-6 and t1 > 0 and t2 > 0

def test_tiles_cover_frame():
    cov = np.zeros((1080, 1920), bool)
    for x, y, w, h in tiles(1920, 1080): cov[y:y + h, x:x + w] = True
    assert cov.all()

def test_nms_merges_tile_duplicates():
    b = np.array([[100, 100, 120, 112, .9], [101, 100, 121, 113, .7], [100, 100, 110, 112, .5], [400, 400, 420, 410, .6]], float)
    assert len(nms(b)) == 2

def test_tracker_handles_gap_and_crossing():
    trk = Tracker(); fps = 15
    for f in range(60):
        t = f / fps; dets = []
        if not 20 <= f < 25: dets.append(Detection(100 + 8 * f, 300, 14, 8, .8, "delta_owa", .9))
        dets.append(Detection(600 - 7 * f, 280 + .5 * f, 12, 10, .7, "quadcopter", .8))
        trk.update(t, dets)
    assert len(trk.tracks) == 2
    v = [analyse(tr) for tr in trk.tracks.values()]
    assert {a["type"] for a in v} == {"delta_owa", "quadcopter"} and all(a["confirmed"] for a in v)

def test_bird_rejected():
    trk = Tracker()
    for f in range(45):
        w = 16 * (1 + .35 * np.sin(2 * np.pi * 4 * f / 15)); trk.update(f / 15, [Detection(200 + 3 * f, 200, w, 8, .5, "unknown", 0)])
    a = analyse(next(iter(trk.tracks.values()))); assert a["pattern"].startswith("flapping") and not a["confirmed"]

def test_close_drone_is_not_called_a_bird_when_the_box_changes_size():
    """Real case (public v0.1): the box flips between one that fits (110 px) and one far too big (300 px)."""
    trk = Tracker(); r = np.random.default_rng(3)
    for f in range(60):
        big = r.random() < .35; w, h = ((305, 130) if big else (125, 82)) * r.normal(1, .05, 2)
        trk.update(f / 10, [Detection(320 - 60 * big, 190 - 40 * big, w, h, .55, "drone", .55)])
    a = [analyse(tr, .1) for tr in trk.tracks.values()]; assert len(a) == 1 and a[0]["confirmed"] and not a[0]["pattern"].startswith("flapping")

def test_one_close_drone_two_boxes_is_one():
    from mainship.detect import nms
    assert len(nms(np.array([[249., 131, 393, 210, .39], [98, 64, 380, 194, .35]]))) == 1
    assert len(nms(np.array([[100., 100, 140, 130, .6], [130, 105, 170, 135, .5]]))) == 2      # two drones side by side stay two

def test_drone_cut_in_half_by_a_part_edge_is_one_box():
    from mainship.detect import seams, tiles
    T = tiles(1280, 720)
    out = seams(np.array([[521., 326, 640, 468, .77], [641, 305, 761, 467, .69]]), T); assert out.tolist() == [[521, 305, 761, 468, .77]]
    assert len(seams(np.array([[300., 326, 400, 468, .77], [401, 305, 500, 467, .69]]), T)) == 2      # touching, but not at an edge: two objects
    assert len(seams(np.array([[521., 100, 640, 168, .77], [641, 305, 761, 467, .69]]), T)) == 2
    whole, rest = [512., 334, 731, 490, .94], [640., 335, 783, 489, .75]
    assert seams(np.array([whole, rest]), T).tolist() == [whole]                                       # the cut-off half next to the whole drone
    assert len(seams(np.array([whole, [660., 335, 803, 489, .75]]), T)) == 2                           # not cut by an edge: a second object

def test_fusion_two_targets_two_cameras():
    F = Fuser([C1, C2]); rng = np.random.default_rng(1)
    paths = {1: lambda t: np.array([2500 - 40 * t, 1500.0, 250.0]), 2: lambda t: np.array([900 + 5 * np.sin(t), 1400.0, 120.0])}
    for f in range(40):
        t = f * 0.2; ct = {"cam1": {}, "cam2": {}}
        for k, path in paths.items():
            for cam, name in ((C1, "cam1"), (C2, "cam2")):
                u, v, _ = cam.project(path(t)); ct[name][k] = (t, Detection(u + rng.normal(0, .3), v + rng.normal(0, .3), 6, 4, .8))
        F.update(t, ct)
    fused = [T for T in F.targets.values() if not getattr(T, "bearing_only", True)]
    assert len(fused) == 2
    for T in fused:
        p = np.array(T.hist[-1][1]); err = min(np.linalg.norm(p - paths[k](T.hist[-1][0])) for k in paths)
        assert err < 30, err
    fast = max(fused, key=lambda T: T.kinematics()["speed_kmh"]); assert abs(fast.kinematics()["speed_kmh"] - 144) < 10
    z = fast.launch_zone("delta_owa"); assert z and abs(z["bearing"] - 90) < 5


def test_yolo2coco(tmp_path):
    import json
    from PIL import Image
    from tools.yolo2coco import convert
    (tmp_path / "img").mkdir(); (tmp_path / "lab").mkdir()
    Image.new("RGB", (100, 50)).save(tmp_path / "img" / "a.jpg")
    Image.new("RGB", (100, 50)).save(tmp_path / "img" / "b.jpg")          # no label file: a negative
    (tmp_path / "lab" / "a.txt").write_text("0 0.5 0.5 0.2 0.4\n")
    coco = convert([(str(tmp_path / "img"), str(tmp_path / "lab"))], str(tmp_path / "out"))
    assert len(coco["images"]) == 2 and len(coco["annotations"]) == 1
    a = coco["annotations"][0]
    assert a["category_id"] == 1 and a["bbox"] == [40.0, 15.0, 20.0, 20.0]
    saved = json.load(open(tmp_path / "out" / "_annotations.coco.json"))
    assert {c["name"] for c in saved["categories"]} == {"drones", "drone"}
    assert (tmp_path / "out" / "s0_a.jpg").exists()


def test_tiled_detector_backend_contract():
    import numpy as np
    from mainship.detect import TiledDetector

    class Fake(TiledDetector):
        name = "fake"
        def _predict(self, images):   # one 10x10 box at each tile's (5,5), full-frame pass returns nothing
            return [np.array([[5, 5, 15, 15, 0.9]]) for _ in images[:-1]] + [np.zeros((0, 5))]

    dets = Fake(imgsz=640)(np.zeros((640, 1280, 3), np.uint8))
    assert dets and all(d.type == "drone" for d in dets)
    xs = sorted(round(d.x) for d in dets)
    assert xs[0] == 10                  # tile offsets applied (first tile at x=0)


def test_rfdetr_rejects_non_apache_sizes():
    import pytest
    from mainship.detect import load_rfdetr
    with pytest.raises(ValueError):
        load_rfdetr(None, "xlarge")


def test_type_classifier_onnx(tmp_path):
    import json
    import numpy as np
    import pytest
    onnx = pytest.importorskip("onnx"); pytest.importorskip("onnxruntime")
    from onnx import helper, TensorProto, numpy_helper
    from mainship.typecls import TypeClassifier
    classes = ["delta_owa", "fpv_quad", "not_drone", "quadcopter"]
    W = np.zeros((len(classes), 3), np.float32); W[3, 0] = 5.0          # 'quadcopter' rises with red
    g = helper.make_graph(
        [helper.make_node("GlobalAveragePool", ["x"], ["p"]), helper.make_node("Flatten", ["p"], ["f"]),
         helper.make_node("Gemm", ["f", "W", "b"], ["logits"], transB=1)],
        "t", [helper.make_tensor_value_info("x", TensorProto.FLOAT, ["n", 3, 96, 96])],
        [helper.make_tensor_value_info("logits", TensorProto.FLOAT, ["n", len(classes)])],
        [numpy_helper.from_array(W, "W"), numpy_helper.from_array(np.zeros(len(classes), np.float32), "b")])
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 17)]); m.ir_version = 8
    onnx.save(m, str(tmp_path / "cls.onnx"))
    json.dump({"classes": classes, "size": 96}, open(tmp_path / "cls.json", "w"))
    tc = TypeClassifier(str(tmp_path / "cls.onnx"))
    red = np.zeros((40, 40, 3), np.uint8); red[..., 2] = 255             # BGR: red
    blue = np.zeros((40, 40, 3), np.uint8); blue[..., 0] = 255
    p = tc.predict([red, blue])
    assert p.shape == (2, 4) and np.allclose(p.sum(1), 1)
    assert classes[int(p[0].argmax())] == "quadcopter" and classes[int(p[1].argmax())] != "quadcopter"
    assert tc.predict([]).shape == (0, 4)

def _seen(conf, seconds, fps=10, found=1.0):
    tr = Tracker(); a = None
    for i in range(int(seconds * fps) + 1):
        t = i / fps; tr.update(t, [Detection(100 + 3 * i, 80, 20, 12, conf, "drone", conf)] if (i * found) % 1 < found else [])
        for T in tr.tracks.values(): a = analyse(T, tr.interval)
    return a

def test_a_sure_camera_may_alert_early_an_unsure_one_waits():
    assert not _seen(0.9, 2.5)["sure"]           # too soon
    assert _seen(0.9, 3.5)["sure"]               # steady and confident
    assert not _seen(0.5, 6)["sure"]             # steady, not confident: the 10 s rule still decides
    assert not _seen(0.9, 6, found=0.5)["sure"]  # confident, but only every other look
