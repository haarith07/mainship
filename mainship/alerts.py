"""Alert rules. A person always decides: the system opens alerts, operators confirm or dismiss them."""
import json, os
_DEBUG = bool(os.environ.get("MAINSHIP_DEBUG_MERGE"))
import numpy as np
from .priors import prior
from .store import now

LOST_AFTER_S = 8.0
# one object, one alert: a new fused target that is where an existing alert's target was (3D within MERGE_M or
# MERGE_FRAC of range, or for single-camera targets the same camera's ray within MERGE_DEG) within MERGE_S takes over that
# alert instead of opening another. Found on the test range (hard_weather, hybrid v4): 14 alerts for 2 drones, because
# every track split (cloud, vibration) made a new target and a new alert while the first was still open.
MERGE_S = 10.0
MERGE_M = 60.0
MERGE_FRAC = 0.06
MERGE_DEG = 2.0
# the longer an object went unseen, the less exactly we know where it went: the match radius grows by MERGE_GROW_PER_S of
# range per second unseen, capped at +MERGE_GROW_MAX. Test range (hard_weather): the Shahed-type re-found after 9.8 s at
# 2.6 km was 220 m from its path prediction (6 % of range = 155 m); with the growth it may be 259 m (10 %).
# Swarm quads at 500 m stay within 50 m.
MERGE_GROW_PER_S = 0.005
MERGE_GROW_MAX = 0.04
PATH_FIT_S = 8.0   # seconds of an alert's own 3D path fitted to predict where it went (see AlertManager._predict)
# A Remote ID serial is one physical drone. If a new alert's target broadcasts the serial an earlier alert already
# matched (seen within RID_MERGE_S), it is that drone re-found: the earlier alert takes the new target over and the new
# one is closed as 'merged'. Test range (hard_weather, hybrid v4): the broadcasting quad split and opened a second alert
# at 16.0 s, matched to the same serial at 17.6 s -> folded into the first. Scorecard: 2 extra alerts -> 1 (the silent
# Shahed-type, re-found 0.8 s after its alert was lost; no serial to go on).
RID_MERGE_S = 60.0
BEARING_ONLY_CONFIRM_S = 10.0   # one camera, no 3D fix: a new alert needs this long, unless the camera is sure of it (track.SURE_S). Test range (hybrid v4, hard_weather): at 4 s, 4 alerts opened on cloud clutter seen by one camera; every real drone in all 6 scenarios alerted through 3D first.
TARGET_MIN_AGE_S = 1.0     # a fused target must exist this long itself (stops brief re-association splits alerting)
# A target placed in 3D must have a believable 3D path before it may alert: wrong cross-camera pairings ("ghosts")
# land in empty sky and jump around. Measured on the test range (det_rfdetr_v4 hybrid, hard_weather/baseline/swarm):
# real drones wobble <= 0.52 % of their range around a straight line over their last 10 fixes, with >= 5 fixes
# before the alert; every ghost had 1.7-7.9 % wobble or only 1-2 fixes.
MIN_FIXES = 5
MAX_WOBBLE = 0.01          # fraction of range
WOBBLE_FLOOR_M = 3.0

def path_ok(T):
    """True if the target has no 3D fixes (single-camera rules apply) or a smooth enough 3D path."""
    h = getattr(T, "hist", None)
    if not h: return True
    if len(h) < MIN_FIXES: return False
    q = np.array([[t, *p] for t, p in h[-10:]], float)
    A = np.c_[q[:, 0], np.ones(len(q))]
    res = q[:, 1:] - A @ np.linalg.lstsq(A, q[:, 1:], rcond=None)[0]
    wobble = float(np.sqrt((res ** 2).sum(1)).mean()); rng = float(np.linalg.norm(q[:, 1:3], axis=1).mean())
    return wobble <= max(WOBBLE_FLOOR_M, MAX_WOBBLE * rng)

STILL = 1.0                  # moved by less than its own size since first seen
BIRD_MEMORY_S = 5.0          # an object placed by several cameras and settled on as a bird doesn't alert the moment the one camera that saw it best loses it


class AlertManager:
    def __init__(self, store): self.store = store; self.by_target = {}; self.alerts = {}; self.patience = 0.0      # patience: set by the engine on a slow computer
    def update(self, t, targets, analyses):
        """targets: Fuser.targets; analyses: {(cam, track): analysis dict}."""
        for T in targets.values():
            if not hasattr(T, "current") or t - T.last_t > 0.01: continue
            A = [analyses[k] for k in T.current if k in analyses]
            if not A: continue
            # the camera with the best (largest) view decides whether it's a bird / not a drone
            view = max(A, key=lambda a: a["size_px"])
            rejected = view["not_drone"] > 0.5 or view["pattern"].startswith(("flapping", "classifier"))
            # a single camera (no 3D fix) needs more evidence before it may alert
            # nor does a view that points at a known plane: what is left must stand on its own
            own = [k for k in T.current if k not in getattr(T, "plane_views", ())]; alone = T.bearing_only or (len(own) < len(T.current) and len({k[0] for k in own}) < 2)
            # a speck that never moved, in any camera, and that no model called a drone: two cameras can both see a flicker of compressed video. No quick alert
            alone = alone or all(a["type"] == "unknown" and a.get("moved", 9) < STILL for a in A)
            confirmed = any(a["confirmed"] and (not alone or a["duration"] >= BEARING_ONLY_CONFIRM_S or a.get("sure")) for a in (analyses[k] for k in own if k in analyses))
            best = max(A, key=lambda a: (a["type"] not in ("unknown", "drone"), a["type_conf"] * a["n"]))
            if "bird check" in view["pattern"]: confirmed = False     # the best view hasn't finished its bird check yet
            known = getattr(T, "aircraft", None)
            if known: rejected = False
            said = self.alerts.get(self.by_target.get(T.id)) or {}
            if said.get("decision") == "confirm": rejected = False      # a person looked and said it is a drone: nothing here may overrule them
            T.reject_streak = (getattr(T, "reject_streak", 0) + 1) if rejected else 0
            if T.reject_streak >= 10: T.not_drone_t = t             # ~2 s of agreement that this is a bird or other non-drone
            ok_now = confirmed and not rejected and not known
            T.confirm_streak = (getattr(T, "confirm_streak", 0) + 1) if ok_now else 0
            T.verdict = dict(type=best["type"], type_conf=best["type_conf"], pattern=view["pattern"] if rejected else best["pattern"],
                             rejected=rejected, confirmed=confirmed and not rejected and not known,
                             known_aircraft=known["callsign"] if known else None, rid=getattr(T, "rid_state", None))
            aid = self.by_target.get(T.id)
            if aid is None and T.verdict["confirmed"] and t - (T.first_t or t) >= TARGET_MIN_AGE_S and path_ok(T) and (T.bearing_only or t - getattr(T, "not_drone_t", -1e9) >= BIRD_MEMORY_S):
                aid = self.same_object(T, targets, t)
                if aid is not None:                               # the same object, re-found: keep its alert (and any decision)
                    a = self.alerts[aid]; self.by_target[T.id] = aid; old = a["target"]; a["target"] = T.id
                    self.store.q("UPDATE alerts SET target_id=? WHERE id=?", (T.id, aid))
                    if a["status"] == "lost": a["status"] = "open"; self.store.q("UPDATE alerts SET status='open', closed_at=NULL WHERE id=?", (aid,))
                    self.store.event(t, "alert_relinked", aid, from_target=old, to_target=T.id)
                    continue
                if _DEBUG: self._debug_merge(T, targets, t)
                label = prior(best["type"])["label"]
                aid = self.store.insert("INSERT INTO alerts(target_id,opened_t,opened_at,type,label,type_conf,status,cameras) VALUES(?,?,?,?,?,?,?,?)",
                                        (T.id, t, now(), best["type"], label, best["type_conf"], "open", json.dumps(sorted({k[0] for k in T.current}))))
                self.by_target[T.id] = aid; self.alerts[aid] = dict(id=aid, target=T.id, status="open", decision=None, opened_t=t)
                self.store.event(t, "alert_opened", aid, type=best["type"], cameras=sorted({k[0] for k in T.current}))
            elif aid is not None and self.alerts[aid]["target"] == T.id:     # (an older piece of a re-linked object no longer drives it)
                a = self.alerts[aid]
                if T.hist and t - T.hist[-1][0] <= 0.01:                    # the alert's own 3D path, across re-links
                    a.setdefault("path", []).append((t, np.asarray(T.hist[-1][1], float))); a["path"] = a["path"][-200:]
                if a["status"] == "lost" and not rejected: a["status"] = "open"; self.store.event(t, "alert_reacquired", aid)
                # auto-rejection is the system's own call, not an operator's: if the same target is then consistently
                # confirmed as a drone again (~2 s), reopen. Found on the test range (hard_weather): a hovering quad was
                # auto-rejected at 13 s during a run of bad views and stayed rejected while it hovered for 27 s more.
                if a["status"] == "auto_rejected" and a["decision"] is None and T.confirm_streak >= 10:
                    a["status"] = "open"; self.store.q("UPDATE alerts SET status='open', closed_at=NULL WHERE id=?", (aid,))
                    self.store.event(t, "alert_reopened", aid, reason="confirmed again after auto-rejection")
                if a["status"] == "open" and known and a["decision"] is None:
                    a["status"] = "known_aircraft"; self.store.q("UPDATE alerts SET status='known_aircraft', closed_at=? WHERE id=?", (now(), aid))
                    self.store.event(t, "alert_known_aircraft", aid, callsign=known["callsign"])
                rid = getattr(T, "remote_id", None)
                if rid and not a.get("rid"):
                    a["rid"] = rid["id"]; self.store.event(t, "remote_id_matched", aid, serial=rid["id"], operator=rid.get("operator"))
                    if self._merge_by_serial(aid, T, t, targets): continue
                if getattr(T, "rid_state", None) == "silent" and not a.get("silent_logged"):
                    a["silent_logged"] = True; self.store.event(t, "no_remote_id", aid)
                if a["status"] == "open" and T.reject_streak >= 10 and a["decision"] is None:   # ~2 s of consistent evidence
                    a["status"] = "auto_rejected"; self.store.q("UPDATE alerts SET status='auto_rejected', closed_at=? WHERE id=?", (now(), aid))
                    self.store.event(t, "alert_auto_rejected", aid, reason=view["pattern"])
                # a later, better type verdict upgrades the alert label
                self.store.q("UPDATE alerts SET type=?, label=?, type_conf=? WHERE id=?", (best["type"], prior(best["type"])["label"], best["type_conf"], aid))
        for aid, a in self.alerts.items():
            T = targets.get(a["target"])
            if a["status"] in ("open", "lost") and (T is None or t - T.last_t > 1.0):
                # its target ended, but another piece of the same object (folded in by Remote ID serial or re-linked)
                # is still seen: follow that one instead of losing the alert
                alive = [targets[i] for i, x in self.by_target.items() if x == aid and i in targets and t - targets[i].last_t <= 1.0]
                if alive:
                    N = max(alive, key=lambda x: x.last_t); old = a["target"]; a["target"] = N.id
                    self.store.q("UPDATE alerts SET target_id=? WHERE id=?", (N.id, aid))
                    self.store.event(t, "alert_relinked", aid, from_target=old, to_target=N.id, reason="earlier piece ended")
                    if a["status"] == "lost": a["status"] = "open"; self.store.q("UPDATE alerts SET status='open', closed_at=NULL WHERE id=?", (aid,))
                    continue
            if a["status"] == "open" and (T is None or t - T.last_t > max(LOST_AFTER_S, self.patience)):
                a["status"] = "lost"; self.store.q("UPDATE alerts SET status='lost', closed_at=? WHERE id=?", (now(), aid))
                self.store.event(t, "alert_lost", aid)
    def _merge_by_serial(self, aid, T, t, targets):
        """Same Remote ID serial as an earlier alert (see RID_MERGE_S): fold `aid` into it. True if merged."""
        a = self.alerts[aid]
        for oid, o in self.alerts.items():
            if oid == aid or o.get("rid") != a["rid"] or o["status"] == "merged": continue
            O = targets.get(o["target"]); last = O.last_t if O is not None else o.get("opened_t", -1e9)
            if t - last > RID_MERGE_S or (o["decision"] is None) != (a["decision"] is None): continue
            old = o["target"]; self.by_target[T.id] = oid
            # keep following the earlier target while it is still being seen: moving the alert onto the new, shorter
            # piece orphaned the quad's main track on the test range (it lived on, the alert was lost 8 s later)
            if O is None or t - O.last_t > 1.0:
                o["target"] = T.id; self.store.q("UPDATE alerts SET target_id=? WHERE id=?", (T.id, oid))
            # lost, or auto-rejected by the system (never an operator's dismissal): the confirmed new piece reopens it.
            # Test range: merging into an auto-rejected quad alert left the quad with no open alert at all.
            if o["status"] in ("lost", "auto_rejected") and o["decision"] is None:
                o["status"] = "open"; self.store.q("UPDATE alerts SET status='open', closed_at=NULL WHERE id=?", (oid,))
            self.store.event(t, "alert_relinked", oid, from_target=old, to_target=o["target"], also=T.id, reason="same Remote ID serial")
            a["status"] = "merged"; a["target"] = None       # it no longer follows anything; later pieces relink to `oid`
            self.store.q("UPDATE alerts SET status='merged', closed_at=? WHERE id=?", (now(), aid))
            self.store.event(t, "alert_merged", aid, into=oid, serial=a["rid"])
            return True
        return False
    def _debug_merge(self, T, targets, t):
        P = np.asarray(T.hist[-1][1], float) if (T.hist and t - T.hist[-1][0] <= 1.0) else None
        print(f"[merge-debug] t={t:.1f} new T{T.id} P={None if P is None else P.round().tolist()} rays={list(getattr(T,'rays',{}))}")
        for aid, a in self.alerts.items():
            O = targets.get(a["target"])
            if O is None: print(f"  alert {aid}: target gone"); continue
            Q = np.asarray(O.hist[-1][1], float) if O.hist else None; k = O.kinematics() if O.hist else None
            Qp = Q + np.asarray(k["vel"], float) * (t - O.hist[-1][0]) if (Q is not None and k) else Q
            d = float(np.linalg.norm(P - Qp)) if (P is not None and Qp is not None) else None
            print(f"  alert {aid} {a['status']}: T{O.id} last {t - O.last_t:.1f}s ago, hist_age {None if not O.hist else round(t - O.hist[-1][0],1)}, "
                  f"Q={None if Q is None else Q.round().tolist()} vel={None if not k else np.round(k['vel']).tolist()} d={d} path_pred={None if self._predict(a, t) is None or P is None else round(float(np.linalg.norm(P - self._predict(a, t))))}")
    def _predict(self, a, t):
        """Where the alert's object should be at t: a straight-line fit to its own 3D path over the last PATH_FIT_S before
        it was last placed. The last target's own velocity can be badly off by the time it drops out (test range,
        hard_weather: 9 m/s for a ~47 m/s Shahed-type, so it came back 609 m from the prediction and opened a 2nd alert)."""
        p = a.get("path") or []
        if len(p) < 5: return None
        t1 = p[-1][0]; q = [(tt, x) for tt, x in p if tt >= t1 - PATH_FIT_S]
        if len(q) < 5 or q[-1][0] - q[0][0] < 1.0: return None
        T_ = np.array([tt for tt, _ in q]); X = np.array([x for _, x in q])
        A = np.c_[T_, np.ones(len(T_))]; coef = np.linalg.lstsq(A, X, rcond=None)[0]
        return coef[0] * t + coef[1]
    def same_object(self, T, targets, t):
        """An existing alert whose target was last seen where T is now (see MERGE_*), or None. The old target's last 3D
        position is carried forward at its own velocity (a Shahed-type at ~50 m/s moves 250 m in 5 s)."""
        def ang(u, v): return float(np.degrees(np.arccos(np.clip(np.dot(u, v) / (np.linalg.norm(u) * np.linalg.norm(v) + 1e-12), -1, 1))))
        best, bd = None, 1e9
        # a 3D position counts if it is fresh (a target that just dropped to one camera still has one)
        P = np.asarray(T.hist[-1][1], float) if (T.hist and t - T.hist[-1][0] <= 1.0) else None
        for aid, a in self.alerts.items():
            if a["status"] == "merged": continue
            O = targets.get(a["target"])
            if O is None or O is T or t - O.last_t > MERGE_S: continue
            Q = self._predict(a, t)
            if Q is None and O.hist:
                Q = np.asarray(O.hist[-1][1], float); k = O.kinematics()
                if k: Q = Q + np.asarray(k["vel"], float) * (t - O.hist[-1][0])
            if P is not None and Q is not None:                   # 3D both: distance
                d = float(np.linalg.norm(P - Q))
                gap = t - (a["path"][-1][0] if a.get("path") else O.last_t)
                frac = MERGE_FRAC + min(MERGE_GROW_MAX, MERGE_GROW_PER_S * max(gap, 0.0))
                if d <= max(MERGE_M, frac * float(np.linalg.norm(P[:2]))) and d < bd: best, bd = aid, d
                continue
            # rays only when T has no fresh 3D position: a 3D-vs-3D pair is judged on distance alone (sharing one
            # camera's track is not enough: that let alert 3 jump onto a wrong cross-camera pairing at 744,589 m)
            for kk, r in (getattr(T, "rays", {}).items() if P is None else ()):
                c = getattr(T, "ray_from", {}).get(kk)
                if Q is not None and c is not None:              # T seen by one camera, O has 3D: is O on T's ray?
                    g = ang(r, Q - np.asarray(c, float))
                    if g <= MERGE_DEG and g * 30 < bd: best, bd = aid, g * 30
                for k2, r2 in getattr(O, "rays", {}).items():     # same camera, (almost) the same ray
                    if kk[0] == k2[0]:
                        g = ang(r, r2)
                        if g <= MERGE_DEG and g * 30 < bd: best, bd = aid, g * 30
            if P is not None and Q is None:                       # T has 3D, O only a ray: is T on O's ray?
                for k2, r2 in getattr(O, "rays", {}).items():
                    c = getattr(O, "ray_from", {}).get(k2)
                    if c is not None:
                        g = ang(r2, P - np.asarray(c, float))
                        if g <= MERGE_DEG and g * 30 < bd: best, bd = aid, g * 30
        return best
    def decide(self, aid, decision, operator="operator", note=""):
        if decision not in ("confirm", "dismiss"): return False
        if aid in self.alerts: self.alerts[aid]["decision"] = decision; self.alerts[aid]["by"] = operator
        elif not self.store.q("SELECT id FROM alerts WHERE id=?", (aid,), one=True): return False       # from before a restart: only in the log, and still to be answered
        self.store.q("UPDATE alerts SET decision=?, operator=?, note=?, decided_at=? WHERE id=?", (decision, operator, note, now(), aid))
        self.store.event(None, "decision", aid, decision=decision, operator=operator, note=note)
        return True
