# Mapping: (0-indexed Excel row, db_column_name, human_label)
# Row layout confirmed from avril-report1_2442026.xlsx:
#   row 9  → date values (datetime.datetime, already parsed by openpyxl)
#   row 10 → time values (datetime.time, already parsed by openpyxl)
#   rows 11-62 → 52 measurement parameters
#   data columns start at index 4

PARAM_MAP: list[tuple[int, str, str]] = [
    (11, "gaz_consommation_nm3",             "Consommation gaz naturel Nm3"),
    (12, "puissance_nette_kw",               "Puissance électrique nette"),
    (13, "gaz_debit_nm3h",                   "Débit gaz naturel Nm3/h"),
    (14, "energie_auxiliaire_kwh",           "Energie auxiliaire kWh"),
    (15, "puissance_brute_kw",               "Puissance brute kW"),
    (16, "heure_fonctionnement",             "Heure de fonctionnement"),
    (17, "energie_alternateur_kwh",          "Energie alternateur kWh"),
    (18, "energie_reactive_kvarh",           "Energie réactive kVARh"),
    (19, "vitesse_rpm",                      "Vitesse rpm"),
    (20, "facteur_puissance",                "Facteur de puissance"),
    (21, "voltage_v",                        "Voltage V"),
    (22, "courant_p1_a",                     "Courant phase 1 A"),
    (23, "courant_p2_a",                     "Courant phase 2 A"),
    (24, "courant_p3_a",                     "Courant phase 3 A"),
    (25, "eau_glacee_debit_m3h",             "Eau glacée débit FM01"),
    (26, "eau_glacee_temp_entree_c",         "Eau glacée T entrée TT02"),
    (27, "eau_glacee_temp_sortie_c",         "Eau glacée T sortie TT01"),
    (28, "eau_glacee_energie_kwh",           "Eau glacée énergie kWh"),
    (29, "eau_glacee_puissance_kw",          "Eau glacée puissance kW"),
    (30, "eau_chaude_rec_debit_m3h",         "Eau chaude rec débit FM02"),
    (31, "eau_chaude_rec_temp_entree_c",     "Eau chaude rec T entrée TT04"),
    (32, "eau_chaude_rec_temp_sortie_c",     "Eau chaude rec T sortie TT03"),
    (33, "eau_chaude_rec_energie_kwh",       "Eau chaude rec énergie kWh"),
    (34, "eau_chaude_rec_puissance_kw",      "Eau chaude rec puissance kW"),
    (35, "alpha_san_debit_m3h",              "Alpha sanitaire débit"),
    (36, "alpha_san_temp_entree_c",          "Alpha sanitaire T entrée TT07"),
    (37, "alpha_san_temp_sortie_c",          "Alpha sanitaire T sortie TT08"),
    (38, "alpha_san_energie_kwh",            "Alpha sanitaire énergie kWh"),
    (39, "alpha_san_puissance_kw",           "Alpha sanitaire puissance kW"),
    (40, "alpha_san_consigne_temp_c",        "Alpha sanitaire consigne T"),
    (41, "alpha_san_lecture_temp_c",         "Alpha sanitaire lecture T"),
    (42, "alpha_debit_m3h",                  "Alpha débit"),
    (43, "alpha_temp_entree_c",              "Alpha T entrée TT09"),
    (44, "alpha_temp_sortie_c",              "Alpha T sortie TT10"),
    (45, "alpha_energie_kwh",               "Alpha énergie kWh"),
    (46, "alpha_puissance_kw",              "Alpha puissance kW"),
    (47, "alpha_consigne_temp_c",           "Alpha consigne T"),
    (48, "alpha_lecture_temp_c",            "Alpha lecture T"),
    (49, "gamma_debit_m3h",                 "Gamma débit"),
    (50, "gamma_temp_entree_c",             "Gamma T entrée TT13"),
    (51, "gamma_temp_sortie_c",             "Gamma T sortie TT14"),
    (52, "gamma_energie_kwh",               "Gamma énergie kWh"),
    (53, "gamma_puissance_kw",              "Gamma puissance kW"),
    (54, "gamma_consigne_temp_c",           "Gamma consigne T"),
    (55, "gamma_lecture_temp_c",            "Gamma lecture T"),
    (56, "rendement_electrique_pct",        "Rendement électrique %"),
    (57, "rendement_thermique_pct",         "Rendement thermique %"),
    (58, "rendement_total_pct",             "Rendement total %"),
    (59, "steg_energie_positive_kwh",       "STEG énergie positive kWh"),
    (60, "steg_energie_negative_kwh",       "STEG énergie négative kWh"),
    (61, "production_energie_positive_kwh", "Production énergie positive kWh"),
    (62, "production_energie_negative_kwh", "Production énergie négative kWh"),
]

# Ordered list of DB column names (same order as PARAM_MAP)
DB_COLS: list[str] = [col for _, col, _ in PARAM_MAP]

# First column index (0-based) that contains actual measurement data
DATA_COL_START: int = 4
