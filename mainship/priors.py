"""Per-type assumptions used for launch-zone estimates. These are PRIORS, to be tuned with real data."""
PRIORS = {
    "delta_owa":        dict(label="Shahed-type",        d=(15, 60), margin=6),
    "fpv_quad":         dict(label="FPV",                d=(2, 10),  margin=8),
    "quadcopter":       dict(label="Quadcopter",         d=(1, 5),   margin=20),
    "fixed_wing_recon": dict(label="Orlan-type",         d=(8, 30),  margin=20),
    "x_wing_loiter":    dict(label="Lancet-type",        d=(5, 40),  margin=10),
    "flying_wing":      dict(label="Flying wing",        d=(3, 30),  margin=15),
    "drone":            dict(label="Drone (type unknown)", d=(1, 30), margin=20),
    "unknown":          dict(label="Unknown object",     d=(1, 30),  margin=25),
}
def prior(t): return PRIORS.get(t, PRIORS["unknown"])
