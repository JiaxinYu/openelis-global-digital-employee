"""Organism catalogue. whonet_org_code values are the commonly used WHONET codes but are
UNVERIFIED against micro_whonet_organism.whonet_org_code in this repo (未確認)."""

# gram codes -> human text
GRAM_TEXT = {
    "GNB": "Gram-negative bacilli",
    "GNCB": "Gram-negative coccobacilli",
    "GPC_CLUSTERS": "Gram-positive cocci in clusters",
    "GPC_PAIRS_CHAINS": "Gram-positive cocci in pairs/chains",
    "GPB": "Gram-positive bacilli",
    "YEAST": "Yeast cells",
}
# every organism must use one of these Gram codes (checked by tests: Gram <-> species consistency)
ORGANISMS = {
    "ecoli": dict(name="Escherichia coli", whonet="eco", gram="GNB", group="ENTEROBACTERALES", yeast=False),
    "kpn": dict(name="Klebsiella pneumoniae", whonet="kpn", gram="GNB", group="ENTEROBACTERALES", yeast=False),
    "ecl": dict(name="Enterobacter cloacae complex", whonet="ecl", gram="GNB", group="ENTEROBACTERALES", yeast=False),
    "pmi": dict(name="Proteus mirabilis", whonet="pmi", gram="GNB", group="ENTEROBACTERALES", yeast=False),
    "mmo": dict(name="Morganella morganii", whonet="mmo", gram="GNB", group="ENTEROBACTERALES", yeast=False),
    "pae": dict(name="Pseudomonas aeruginosa", whonet="pae", gram="GNB", group="PSEUDOMONAS", yeast=False),
    "aba": dict(name="Acinetobacter baumannii", whonet="aba", gram="GNCB", group="ACINETOBACTER", yeast=False),
    "sma": dict(name="Stenotrophomonas maltophilia", whonet="sma", gram="GNB", group=None, yeast=False),
    "sau": dict(name="Staphylococcus aureus", whonet="sau", gram="GPC_CLUSTERS", group="STAPHYLOCOCCUS", yeast=False),
    "cons": dict(name="Staphylococcus epidermidis (CoNS)", whonet="sep", gram="GPC_CLUSTERS", group="STAPHYLOCOCCUS",
                 yeast=False),
    "mlu": dict(name="Micrococcus luteus", whonet="mlu", gram="GPC_CLUSTERS", group=None, yeast=False),
    "cdip": dict(name="Corynebacterium spp.", whonet="cdi", gram="GPB", group=None, yeast=False),
    "efa": dict(name="Enterococcus faecalis", whonet="efa", gram="GPC_PAIRS_CHAINS", group="ENTEROCOCCUS", yeast=False),
    "efm": dict(name="Enterococcus faecium", whonet="efm", gram="GPC_PAIRS_CHAINS", group="ENTEROCOCCUS", yeast=False),
    "sag": dict(name="Streptococcus agalactiae", whonet="sag", gram="GPC_PAIRS_CHAINS", group=None, yeast=False),
    "cal": dict(name="Candida albicans", whonet="cal", gram="YEAST", group=None, yeast=True),
    "cgl": dict(name="Candida glabrata", whonet="cgl", gram="YEAST", group=None, yeast=True),
}
# species-level keyword -> expected Gram code (independent oracle used by tests)
EXPECTED_GRAM_BY_NAME = {
    "Escherichia": "GNB", "Klebsiella": "GNB", "Enterobacter": "GNB", "Proteus": "GNB", "Morganella": "GNB",
    "Pseudomonas": "GNB", "Stenotrophomonas": "GNB", "Acinetobacter": "GNCB", "Staphylococcus": "GPC_CLUSTERS",
    "Micrococcus": "GPC_CLUSTERS", "Corynebacterium": "GPB", "Enterococcus": "GPC_PAIRS_CHAINS",
    "Streptococcus": "GPC_PAIRS_CHAINS", "Candida": "YEAST",
}
