"""
Expected disenchant results for armor and weapons, from the standard Classic
disenchant tables (item quality and item level decide the materials).
  from disenchant import outcomes
  outcomes("Uncommon", 52, weapon=False) -> [(material, chance, average qty), ...]
These are long-run averages, not guarantees: one green gives dust OR an
essence OR (rarely) a shard.
"""

# Uncommon: (lowest ilvl, highest ilvl, dust, avg dust, essence, avg essence, shard or None).
# Armor gives dust 75% / essence 20% / shard 5%; weapons swap dust and essence.
UNCOMMON = [
    (5, 15, "Strange Dust", 1.5, "Lesser Magic Essence", 1.5, None),
    (16, 20, "Strange Dust", 2.5, "Greater Magic Essence", 1.5, "Small Glimmering Shard"),
    (21, 25, "Strange Dust", 5.0, "Lesser Astral Essence", 1.5, "Small Glimmering Shard"),
    (26, 30, "Soul Dust", 1.5, "Greater Astral Essence", 1.5, "Large Glimmering Shard"),
    (31, 35, "Soul Dust", 3.5, "Lesser Mystic Essence", 1.5, "Small Glowing Shard"),
    (36, 40, "Vision Dust", 1.5, "Greater Mystic Essence", 1.5, "Large Glowing Shard"),
    (41, 45, "Vision Dust", 3.5, "Lesser Nether Essence", 1.5, "Small Radiant Shard"),
    (46, 50, "Dream Dust", 1.5, "Greater Nether Essence", 1.5, "Large Radiant Shard"),
    (51, 55, "Dream Dust", 3.5, "Lesser Eternal Essence", 1.5, "Small Brilliant Shard"),
    (56, 60, "Illusion Dust", 1.5, "Greater Eternal Essence", 1.5, "Large Brilliant Shard"),
    (61, 65, "Illusion Dust", 3.5, "Greater Eternal Essence", 2.5, "Large Brilliant Shard"),
]
# Rare: one shard (a 0.5% Nexus Crystal from item level 56 up).
RARE = [(11, 25, "Small Glimmering Shard"), (26, 30, "Large Glimmering Shard"), (31, 35, "Small Glowing Shard"),
        (36, 40, "Large Glowing Shard"), (41, 45, "Small Radiant Shard"), (46, 50, "Large Radiant Shard"),
        (51, 55, "Small Brilliant Shard"), (56, 99, "Large Brilliant Shard")]
# Epic: (low, high, material, average qty).
EPIC = [(40, 45, "Small Radiant Shard", 3.0), (46, 50, "Large Radiant Shard", 3.0), (51, 55, "Small Brilliant Shard", 3.0),
        (56, 60, "Nexus Crystal", 1.0), (61, 99, "Nexus Crystal", 1.5)]
# Enchanting skill needed, by item level (approximate Classic values).
SKILL = [(20, 1), (25, 25), (30, 50), (35, 75), (40, 100), (45, 125), (50, 150), (55, 175), (60, 200), (999, 225)]


def outcomes(quality, ilvl, weapon=False):
    if not ilvl:
        return []
    if quality == "Uncommon":
        for lo, hi, dust, dq, ess, eq, shard in UNCOMMON:
            if lo <= ilvl <= hi:
                pd, pe = (0.20, 0.75) if weapon else (0.75, 0.20)
                out = [(dust, pd, dq), (ess, pe, eq)]
                if shard:
                    out.append((shard, 0.05, 1.0))
                return out
    if quality == "Rare":
        for lo, hi, shard in RARE:
            if lo <= ilvl <= hi:
                out = [(shard, 0.995 if ilvl >= 56 else 1.0, 1.0)]
                if ilvl >= 56:
                    out.append(("Nexus Crystal", 0.005, 1.0))
                return out
    if quality == "Epic":
        for lo, hi, mat, q in EPIC:
            if lo <= ilvl <= hi:
                return [(mat, 1.0, q)]
    return []


def skill_needed(ilvl):
    return next(s for top, s in SKILL if (ilvl or 0) <= top)
