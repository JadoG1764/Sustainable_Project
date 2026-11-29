"""Collect the 328 reviewed plants' available NH3 data for allocation review.

Uses the existing FRS-linked NEI process extract and the eGRID heat-proxy review.
Candidate facility totals may include non-generation processes and are not FABRIC
inputs. Unresolved plants remain unresolved in the production pipeline.
"""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path

from prepare_fabric_inputs import write_csv


def load_csv(path):
    """Read all rows of a UTF-8 research CSV as dictionaries."""
    with path.open(newline='', encoding='utf-8') as handle:
        return list(csv.DictReader(handle))


def positive_number(value, label, zero=True):
    """Parse a finite nonnegative number, optionally requiring a positive value."""
    number = float(value)
    if not math.isfinite(number) or number < 0 or (not zero and number == 0):
        raise ValueError(f'{label}: invalid nonnegative number')
    return number


def collect(review, processes):
    """Reconcile reviewed NEI processes and heat proxies into plant research candidates."""
    grouped = defaultdict(list)
    seen = set()
    for row in processes:
        identity = tuple(row[k] for k in ('plant_code', 'FACILITY_ID', 'UNIT_ID',
                                            'REL_POINT_ID', 'PROCESS_ID'))
        if identity in seen:
            raise ValueError(f'Duplicate process: {identity}')
        seen.add(identity)
        positive_number(row['ANN_VALUE'], 'NEI annual mass')
        grouped[row['plant_code']].append(row)
    rows = []
    for plant in review:
        code = plant['plant_code']
        records = grouped.get(code, [])
        facility_ids = sorted({r['FACILITY_ID'] for r in records})
        mass = sum(float(r['ANN_VALUE']) for r in records) if records else None
        if records and not math.isclose(mass, float(plant['local_2023_facility_nh3_short_tons']),
                                        rel_tol=1e-10, abs_tol=1e-10):
            raise ValueError(f'{code}: process records do not reconcile with the review')
        heat_proxy = None
        if plant['2021_usable_heat_proxy'] == 'True':
            prior_mass = positive_number(plant['2021_mass'], f'{code} prior mass')
            prior_heat = positive_number(plant['2021_heat'], f'{code} prior heat', zero=False)
            heat = positive_number(plant['combustion_heat_mmbtu'], f'{code} current heat')
            heat_proxy = prior_mass * heat / prior_heat
            if not math.isclose(heat_proxy, float(plant['2021_heat_scaled_electricity_tons']),
                                rel_tol=1e-10, abs_tol=1e-10):
                raise ValueError(f'{code}: heat proxy does not reconcile with the review')
        rows.append({
            'plant_code': code, 'plant_name': plant['plant_name'], 'state': plant['PSTATABB'],
            'subregion': plant['subregion'], 'generation_mwh_2023': plant['generation_mwh'],
            'nei_2023_facility_ids': ';'.join(facility_ids),
            'nei_2023_facility_nh3_short_tons': '' if mass is None else mass,
            'nei_2023_sccs': ';'.join(sorted({r['SCC'] for r in records})),
            'nei_2023_process_count': len(records),
            'nei_multiple_plants_per_facility': any(int(r['oris_count_sharing_eis']) > 1 for r in records),
            'electric_allocation_factor_2023': plant['ELCALLOC'],
            'egrid_2021_nh3_mass_short_tons': plant['2021_mass'],
            'egrid_2021_combustion_heat_mmbtu': plant['2021_heat'],
            'combustion_heat_mmbtu_2023': plant['combustion_heat_mmbtu'],
            'egrid_2021_heat_proxy_short_tons': '' if heat_proxy is None else heat_proxy,
            'review_status': plant['review_status'],
            'notes': ('NEI is a facility/process total; select generation units and check completeness and CHP allocation. '
                      'Heat proxy assumes unchanged 2021 emissions per electricity-allocated heat; '
                      'verify unit, fuel and allocation changes. Empty means unavailable, not zero.'),
        })
    if len({r['plant_code'] for r in rows}) != len(rows):
        raise ValueError('Duplicate plant code in review')
    if set(grouped) - {r['plant_code'] for r in rows}:
        raise ValueError('NEI process extract contains plants absent from review')
    return rows


def main():
    """Write research candidate tables and provenance without changing model inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=Path(__file__).resolve().parents[1] / 'data')
    args = parser.parse_args()
    directory = args.data_dir / 'processed/fabric_nh3_recovery'
    review = directory / 'plant_recovery_review.csv'
    processes = directory / 'verified_local_2023_nh3_processes.csv'
    rows = collect(load_csv(review), load_csv(processes))
    output = directory / 'available_plant_nh3_candidates.csv'
    write_csv(output, rows)
    available = [row for row in rows if row['nei_2023_process_count']
                 or row['egrid_2021_heat_proxy_short_tons'] != '']
    subset = directory / 'available_plants_only.csv'
    # An empty available subset still needs the complete review schema.
    with subset.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(available)
    metadata = {
        'description': 'Research candidates for the original unresolved plants; not production FABRIC inputs',
        'plant_count': len(rows),
        'plants_with_nei_2023_facility_data': sum(bool(r['nei_2023_process_count']) for r in rows),
        'plants_with_egrid_2021_heat_proxy': sum(r['egrid_2021_heat_proxy_short_tons'] != '' for r in rows),
        'plants_with_either': sum(bool(r['nei_2023_process_count']) or r['egrid_2021_heat_proxy_short_tons'] != '' for r in rows),
        'source_sha256': {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (review, processes)},
        'output_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
        'available_plants_only_sha256': hashlib.sha256(subset.read_bytes()).hexdigest(),
        'limitations': ['NEI facility matches are not verified electricity-process allocation or complete coverage',
                        '2021 heat proxies are estimates and require technology/CHP review',
                        'This report does not replace production inputs or their explicit zero-NH3 assumption'],
    }
    output.with_suffix('.metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    print(json.dumps(metadata, indent=2))


if __name__ == '__main__':
    main()
