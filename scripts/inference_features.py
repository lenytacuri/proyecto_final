"""Generate the model's input from a local mmCIF and explicit chain roles."""

import argparse
from collections import Counter
from itertools import combinations
import json
import math
from pathlib import Path
import re
import sys

import gemmi
import numpy as np

from backbone_core import extract_rows
from geometry_core import measure, read_residues

ROOT = Path(__file__).resolve().parents[1]


def chemistry(rows):
    # Share the versioned amino-acid reference with the dbt transformation.
    sql = (ROOT / "dbt/macros/amino_acid_properties.sql").read_text()
    entries = re.findall(r"\('([A-Z])','([A-Z]+)','([a-z_]+)',(-?[\d.]+)\)", sql)
    if len(entries) != 20:
        raise ValueError("Expected 20 amino acids in the dbt reference")
    counts = Counter((r["amino_acid"], r["residue_name"]) for r in rows if r["is_standard"])
    n = {aa: counts[aa, residue] for aa, residue, _, _ in entries}
    total = sum(n.values())
    result = {"N_SELECTED": len(rows), "N_SUPPORTED": total}
    result["MEAN_KD_HYDROPATHY"] = (
        round(sum(n[aa] * float(value) for aa, _, _, value in entries) / total, 6)
        if total else None
    )
    result["AA_ENTROPY_BITS"] = (
        -sum(round(p * math.log2(p), 12) for count in n.values() if (p := count / total))
        if total else None
    )
    groups = {g: ''.join(a for a, _, c, _ in entries if c == g)
              for g in ("nonpolar", "polar_uncharged", "acidic", "basic")}
    groups.update(aromatic_ring="FWYH", sulfur_containing="CM", aliphatic_avil="AVIL")
    for key, count in ({f"AA_{a}": c for a, c in n.items()} |
                       {g.upper(): sum(n[a] for a in aas) for g, aas in groups.items()}).items():
        result[f"N_{key}"] = count
        result[f"FRACTION_{key}"] = count / total if total else None
    return result


def backbone(rows):
    result = {}
    for angle in ("phi", "psi", "omega"):
        values = [math.radians(round(r[f"{angle}_deg"], 8))
                  for r in rows if r[f"{angle}_deg"] is not None]
        s = round(sum(round(math.sin(v), 12) for v in values) / len(values), 12) if values else None
        c = round(sum(round(math.cos(v), 12) for v in values) / len(values), 12) if values else None
        radius = round(min(1., math.hypot(s, c)), 12) if values else None
        prefix = angle.upper()
        result.update({
            f"{prefix}_MEAN_SIN": s, f"{prefix}_MEAN_COS": c,
            f"{prefix}_RESULTANT_LENGTH": radius,
            f"{prefix}_CIRCULAR_MEAN_DEG": round(math.degrees(math.atan2(s, c)), 8)
            if radius is not None and radius > 1e-8 else None,
            f"{prefix}_CIRCULAR_VARIANCE": 1 - radius if radius is not None else None,
        })
    for metric in ("tau_deg", "n_ca_length", "ca_c_length", "peptide_cn_length"):
        values = [round(r[metric], 8) for r in rows if r[metric] is not None]
        mean = round(sum(values) / len(values), 8) if values else None
        std = round(math.sqrt(sum((x - mean)**2 for x in values) / len(values)), 8) if values else None
        result[f"{metric.upper()}_MEAN"] = mean
        result[f"{metric.upper()}_STD_POP"] = std
    return result


def build_features(path, ligand, receptor):
    residues, _ = read_residues(path, ligand, receptor)
    left, right = ([r for r in residues if r["partner"] == side] for side in ("L", "R"))
    a, b = (np.array([[r[k] for k in ("x", "y", "z")] for r in side]) for side in (left, right))
    da, _, db, _, qa, qb, pairs = measure(a, b)
    selected = [[r for r, d in zip(side, distances) if d < q]
                for side, distances, q in ((left, da, qa), (right, db, qb))]
    result = dict(N_LIGAND=len(left), N_RECEPTOR=len(right),
                  MIN_DISTANCE_ANGSTROM=float(da.min()),
                  Q1_LIGAND_ANGSTROM=qa, Q1_RECEPTOR_ANGSTROM=qb,
                  N_SELECTED_Q1_LIGAND=len(selected[0]), N_SELECTED_Q1_RECEPTOR=len(selected[1]),
                  SELECTED_PAIRS_LT10=int(np.sum(pairs["v"] < 10)), SELECTED_PAIR_COUNT=len(pairs))
    for role, rows in zip(("LIGAND", "RECEPTOR"), selected):
        result[f"{role}_N_SELECTED"] = len(rows)
        for i, row in enumerate(rows):
            row.update(residue_id=str(i), geometry_id="inference")
        result.update({f"{role}_CHEM_{k}": v for k, v in chemistry(rows).items()})
        result.update({f"{role}_BACKBONE_{k}": v for k, v in backbone(extract_rows(path, rows)).items()})
    contract = json.loads((ROOT / "docs/contrato_modelo.json").read_text())
    return {col["name"]: result[col["name"]] for col in contract["firma"]["inputs"]}


def resolve_pdb(pdb_id, cache):
    """Resolve a classic PDB ID using the existing RCSB cache and downloader."""
    import requests
    from rcsb_download import fetch_resource

    pdb_id = pdb_id.strip().upper()
    if not re.fullmatch(r"[0-9][A-Z0-9]{3}", pdb_id):
        raise ValueError("Expected a four-character PDB ID")
    with requests.Session() as session:
        receipt = fetch_resource(session, cache, pdb_id, "structure")
    if receipt["status"] == "not_found":
        raise ValueError(f"PDB structure not found: {pdb_id}")
    if receipt["status"] not in {"cached", "downloaded"}:
        raise RuntimeError(f"Could not retrieve PDB structure: {pdb_id}")
    return Path(cache) / receipt["path"]


def features_from_pdb(pdb_id, ligand, receptor, cache):
    return build_features(resolve_pdb(pdb_id, cache), ligand, receptor)


def protein_chain_pairs(path):
    """List pairs of author chain IDs in the first deposited model."""
    structure = gemmi.read_structure(str(path))
    if not len(structure):
        raise ValueError("The structure has no models")
    chains = sorted({chain.name for chain in structure[0] if any(
        gemmi.find_tabulated_residue(res.name).is_amino_acid()
        and any(atom.name == "CA" and atom.element.name == "C" and atom.occ > 0
                and np.isfinite([atom.pos.x, atom.pos.y, atom.pos.z]).all() for atom in res)
        for res in chain
    )})
    return list(combinations(chains, 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--structure", type=Path)
    source.add_argument("--pdb")
    parser.add_argument("--cache", type=Path, default=ROOT / "data" / "rcsb")
    parser.add_argument("--ligand", nargs="+")
    parser.add_argument("--receptor", nargs="+")
    args = parser.parse_args()
    if bool(args.ligand) != bool(args.receptor):
        parser.error("Indica ambos grupos de cadenas o usa el menú.")
    path = args.structure or resolve_pdb(args.pdb, args.cache)
    ligand, receptor = args.ligand, args.receptor
    if not ligand:
        pairs = protein_chain_pairs(path)
        if not pairs:
            parser.error("El primer modelo contiene menos de dos cadenas proteicas con Cα.")
        print("Pares del primer modelo depositado. Revisa el ensamblaje biológico en RCSB.", file=sys.stderr)
        for i, (a, b) in enumerate(pairs, 1):
            print(f"{i}. {a} – {b}", file=sys.stderr)
        try:
            print("Número de par: ", end="", file=sys.stderr, flush=True)
            choice = int(input())
            if not 1 <= choice <= len(pairs):
                raise ValueError()
            a, b = pairs[choice - 1]
            print(f"Cadena que se usará como ligando ({a}/{b}): ", end="", file=sys.stderr, flush=True)
            role = input().strip()
            if role not in (a, b):
                raise ValueError()
        except (ValueError, EOFError):
            parser.error("Selecciona un número y una cadena válidos.")
        ligand, receptor = [role], [b if role == a else a]
    print(json.dumps(build_features(path, ligand, receptor), allow_nan=False))
