"""Prepare CONUS eGRID subregion electricity factors for FABRIC.

SO2/NOx: eGRID2023. NH3: 2023 NEI generation processes, with explicitly
identified 2021 eGRID plant-rate and unit-heat fallbacks. Unresolved NH3 is zero.
"""

import argparse
from collections import defaultdict
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import sys
import zipfile

from openpyxl import load_workbook

CAPACITY_MW = 100
AVERAGE_LOAD = 0.70
HOURS_PER_YEAR = 8760
ANNUAL_ENERGY_MWH = CAPACITY_MW * AVERAGE_LOAD * HOURS_PER_YEAR
KG_PER_LB = 0.45359237
CONUS_SUBREGIONS = set('AZNM CAMX ERCT FRCC MROE MROW NEWE NWPP NYCW NYLI NYUP RFCE RFCM RFCW RMPA SPNO SPSO SRMV SRMW SRSO SRTV SRVC'.split())
EGRID_FILE = 'egrid2023_data_rev2.xlsx'
NH3_FALLBACK_FILE = 'egrid2021-draft-nh3-emissions.xlsx'
NEI_FILE = 'SmokeFlatFile_POINT_20260720.zip'
NEI_FIELDS = ('FACILITY_ID', 'UNIT_ID', 'REL_POINT_ID', 'PROCESS_ID', 'SCC',
              'ANN_VALUE', 'ORIS_FACILITY_CODE', 'ORIS_BOILER_ID', 'CALC_YEAR')


def nonnegative(value, label):
    """Coerce a source cell to a finite, nonnegative number; reject booleans."""
    if isinstance(value, bool):
        raise ValueError(f'{label}: invalid number')
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f'{label}: expected finite nonnegative number')
    return number


def identifier(value):
    """Normalize source identifiers while preserving text and removing numeric .0."""
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def workbook_rows(path, sheet):
    """Yield named eGRID rows after its two header rows, closing the workbook."""
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = workbook[sheet].iter_rows(values_only=True)
        next(rows)  # Descriptive headers; field codes occupy the second row.
        codes = next(rows)
        for row in rows:
            if row[0] is not None:
                yield dict(zip(codes, row))
    finally:
        workbook.close()


def load_egrid(path):
    """Load 2023 CONUS subregions, plants, and units; reconcile generation totals."""
    regions = {}
    for row in workbook_rows(path, 'SRL23'):
        code = row['SUBRGN']
        if code not in CONUS_SUBREGIONS:
            continue
        if row['YEAR'] != 2023 or code in regions:
            raise ValueError(f'{code}: duplicate subregion or unexpected year')
        for field in ('SRNGENAN', 'SRNOXRTA', 'SRSO2RTA'):
            nonnegative(row[field], f'{code}/{field}')
        if row['SRNGENAN'] <= 0:
            raise ValueError(f'{code}: no net generation')
        regions[code] = row
    if regions.keys() != CONUS_SUBREGIONS:
        raise ValueError('eGRID must contain all 22 CONUS subregions')
    plants = {}
    for row in workbook_rows(path, 'PLNT23'):
        if row['SUBRGN'] not in regions:
            continue
        code = identifier(row['ORISPL'])
        if row['YEAR'] != 2023 or code in plants:
            raise ValueError(f'{code}: duplicate plant or unexpected year')
        plants[code] = row
    for code, region in regions.items():
        generation = sum(float(p['PLNGENAN'] or 0) for p in plants.values() if p['SUBRGN'] == code)
        if not math.isclose(generation, region['SRNGENAN'], rel_tol=1e-9, abs_tol=.01):
            raise ValueError(f'{code}: plant generation does not reconcile with subregion total')
    units = set()
    for row in workbook_rows(path, 'UNT23'):
        code = identifier(row['ORISPL'])
        if code in plants:
            units.add((code, identifier(row['UNITID'])))
    return regions, plants, units


def load_nh3_fallback(path):
    """Load draft 2021 plant NH3 rates and the historical EIS-to-eGRID unit crosswalk."""
    rates = {}
    for row in workbook_rows(path, '2021 NH3 Plant-level Data'):
        if row['YEAR'] != 2021:
            raise ValueError('NH3 fallback must be the 2021 plant sheet')
        code = identifier(row['ORISPL'])
        if code in rates:
            raise ValueError(f'{code}: duplicate NH3 fallback plant')
        rate = row['PLNH3RTA']
        rates[code] = None if rate is None else nonnegative(rate, f'{code}/PLNH3RTA')
    crosswalk = defaultdict(set)
    for row in workbook_rows(path, 'eGRID-NEI Crosswalk'):
        if row['EISFID'] is not None and row['EISUID'] is not None:
            crosswalk[(identifier(row['EISFID']), identifier(row['EISUID']))].add(
                (identifier(row['ORISPL']), identifier(row['UNITID'])))
    return rates, crosswalk


def load_heat_proxies(egrid_path, supplement, plants):
    """Estimate from matching 2021 unit emissions and 2023 unadjusted heat.

    Require every active 2023 combustion unit to match one 2021 unit with
    unchanged prime mover and primary fuel. Apply current CHP allocation once.
    """
    prior = defaultdict(list)
    for row in workbook_rows(supplement, '2021 NH3 Unit-level Data'):
        if row['YEAR'] != 2021:
            raise ValueError('Unexpected year in 2021 NH3 unit sheet')
        prior[(identifier(row['ORISPL']), identifier(row['UNITID']))].append(row)
    current = defaultdict(list)
    for row in workbook_rows(egrid_path, 'UNT23'):
        code = identifier(row['ORISPL'])
        if code in plants and row['HTIAN'] is not None and float(row['HTIAN']) > 0:
            current[code].append(row)
    result = {}
    for code, rows in current.items():
        allocation = plants[code]['ELCALLOC'] if plants[code]['CHPFLAG'] == 'Yes' else 1
        if allocation is None:
            continue
        allocation = nonnegative(allocation, f'{code}/ELCALLOC')
        if allocation > 1:
            raise ValueError(f'{code}: electric allocation greater than one')
        total = 0.0
        for row in rows:
            candidates = [r for r in prior[(code, identifier(row['UNITID']))]
                          if r['FUELU1'] == row['FUELU1'] and r['PRMVR'] == row['PRMVR']
                          and r['NH3AN'] is not None and r['HTIAN'] is not None
                          and float(r['HTIAN']) > 0]
            if len(candidates) != 1:
                break
            old = candidates[0]
            total += (nonnegative(old['NH3AN'], f'{code}/2021 NH3')
                      * nonnegative(row['HTIAN'], f'{code}/2023 heat')
                      / nonnegative(old['HTIAN'], f'{code}/2021 heat'))
        else:
            result[code] = total * allocation
    return result


def load_reviewed_frs_processes(path, plants):
    """Recover unambiguous FRS-linked generation and waste-to-energy processes.

    Facility links are not sufficient for arbitrary industrial SCCs. Restrict
    waste processes to municipal waste generation; retain every process identity.
    """
    grouped = defaultdict(list)
    with path.open(newline='', encoding='utf-8') as handle:
        for row in csv.DictReader(handle):
            code = row['plant_code']
            if code not in plants or row['POLL'] != 'NH3' or row['CALC_YEAR'] != '2023':
                raise ValueError(f'Invalid reviewed FRS process for plant {code}')
            grouped[code].append(row)
    totals = {}
    for code, rows in grouped.items():
        # Reject ambiguous multi-plant or multi-facility links entirely.
        if any(r['oris_count_sharing_eis'] != '1' for r in rows):
            continue
        if len({r['FACILITY_ID'] for r in rows}) != 1:
            continue
        if not all(r['SCC'].startswith(('101', '201')) or
                   (plants[code]['PLPRMFL'] == 'MSW' and r['SCC'].startswith(('501', '503')))
                   for r in rows):
            continue
        identities = [(r['FACILITY_ID'], r['UNIT_ID'], r['REL_POINT_ID'], r['PROCESS_ID']) for r in rows]
        if len(set(identities)) != len(identities):
            raise ValueError(f'{code}: duplicate reviewed NEI process')
        totals[code] = sum(nonnegative(r['ANN_VALUE'], f'{code}/NEI NH3') for r in rows)
    return totals


def read_nei_nh3(path):
    """Stream the FF10 inventory without unpacking its multi-GB CSV."""
    with zipfile.ZipFile(path) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith('.csv')]
        if len(names) != 1:
            raise ValueError('NEI archive must contain exactly one point CSV')
        with archive.open(names[0]) as raw:
            handle = io.TextIOWrapper(raw, encoding='utf-8-sig', newline='')
            metadata = {}
            for line in handle:
                if not line.startswith('#'):
                    header = next(csv.reader([line]))
                    break
                key, _, value = line.strip().lstrip('#').partition('=')
                metadata[key] = value
            else:
                raise ValueError('Empty NEI file')
            if any(metadata.get(k) != v for k, v in {
                'FORMAT': 'FF10_POINT', 'YEAR': '2023', 'VALUE_UNITS': 'TON',
            }.items()):
                raise ValueError('Expected 2023 FF10_POINT NEI emissions in short tons')
            if not {'POLL', *NEI_FIELDS} <= set(header):
                raise ValueError('NEI point file lacks required fields')
            indexes = {key: header.index(key) for key in ('POLL', *NEI_FIELDS)}
            for row in csv.reader(handle):
                if not row:
                    continue
                if row[indexes['POLL']].strip() == 'NH3':
                    yield {key: row[indexes[key]].strip() for key in NEI_FIELDS}


def match_nei_nh3(rows, plants, units, crosswalk):
    """Accept exact generation-unit matches or explicitly electric-generation SCCs.

    101 = utility external combustion; 201 = electric-generation engines/turbines.
    Industrial processes require an exact current unit match. A historical EIS
    unit crosswalk is accepted only when unique and consistent with any ORIS ID.
    """
    facilities = defaultdict(set)
    for (facility, _), candidates in crosswalk.items():
        facilities[facility].update(plant for plant, _ in candidates)
    totals = defaultdict(float)
    methods = defaultdict(set)
    counts = defaultdict(int)
    seen = set()
    for row in rows:
        direct = row['ORIS_FACILITY_CODE']
        key = (direct, row['ORIS_BOILER_ID'])
        matches = crosswalk.get((row['FACILITY_ID'], row['UNIT_ID']), set())
        unit = None
        if key in units:
            unit = key
        elif len(matches) == 1:
            candidate = next(iter(matches))
            if candidate in units and (not direct or candidate[0] == direct):
                unit = candidate
        if unit:
            plant = unit[0]
            method = 'exact_unit'
        elif row['SCC'].startswith(('101', '201')):
            candidates = facilities.get(row['FACILITY_ID'], set())
            if direct in plants:
                plant = direct
                method = 'oris_electric_generation_scc'
            elif not direct and len(candidates) == 1 and next(iter(candidates)) in plants:
                plant = next(iter(candidates))
                method = 'eis_facility_electric_generation_scc'
            else:
                counts['unmatched_or_non_generation_nh3_rows'] += 1
                continue
        else:
            counts['unmatched_or_non_generation_nh3_rows'] += 1
            continue
        identity = tuple(row[k] for k in ('FACILITY_ID', 'UNIT_ID', 'REL_POINT_ID', 'PROCESS_ID'))
        if identity in seen:
            raise ValueError(f'Duplicate NEI NH3 process record: {identity}')
        seen.add(identity)
        mass = nonnegative(row['ANN_VALUE'], f'NEI {identity}')
        totals[plant] += mass
        methods[plant].add(method)
        counts['matched_nh3_rows'] += 1
        if row['CALC_YEAR'] != '2023':
            counts['matched_rows_with_other_calculation_year'] += 1
    return totals, methods, dict(counts)


def build_nh3(plants, observed, methods, fallback, heat_proxies=None):
    """Audit plant NH3 using NEI, noncombustion zero, plant rate, then heat proxy.

    Apply current CHP allocation to NEI; unresolved mass is explicitly set to zero."""
    heat_proxies = heat_proxies or {}
    audit = []
    for code, plant in sorted(plants.items()):
        generation = float(plant['PLNGENAN'] or 0)
        heat = nonnegative(plant['PLHTIAN'] or 0, f'{code}/PLHTIAN')
        mass = None
        source = 'unresolved'
        allocation = plant['ELCALLOC'] if plant['CHPFLAG'] == 'Yes' else 1
        if code in observed and allocation is not None:
            allocation = nonnegative(allocation, f'{code}/ELCALLOC')
            if allocation > 1:
                raise ValueError(f'{code}: electric allocation greater than one')
            mass = observed[code] * allocation
            source = 'nei_2023'
        elif heat == 0 and (plant['PLFUELCT'] in {'WIND', 'SOLAR', 'HYDRO', 'NUCLEAR'}
                            or plant['PLPRMFL'] in {'MWH', 'FWH'} or generation <= 0):
            mass, source = 0.0, 'no_reported_combustion'
        elif fallback.get(code) is not None and generation > 0:
            mass = fallback[code] * generation / 2000
            source = 'egrid_2021_plant_rate_proxy'
        elif code in heat_proxies:
            mass, source = heat_proxies[code], 'egrid_2021_unit_heat_proxy'
        if source == 'unresolved':
            mass = 0.0  # Explicit missing-data assumption, not a measured zero.
        audit.append({
            'plant_code': code, 'plant_name': plant['PNAME'],
            'subregion': plant['SUBRGN'], 'generation_mwh': generation,
            'combustion_heat_mmbtu': heat, 'nh3_source': source,
            'electricity_nh3_short_tons': mass,
            'nei_match_methods': ';'.join(sorted(methods.get(code, set()))),
        })
    return audit


def prepare_inputs(regions, audit):
    """Build regional pollutant rates and annual facility masses with NH3 provenance."""
    records = []
    for code, region in sorted(regions.items()):
        selected = [row for row in audit if row['subregion'] == code]
        total = sum(row['electricity_nh3_short_tons'] for row in selected)
        generation = region['SRNGENAN']
        proxies = [row for row in selected if row['nh3_source'] in {
            'egrid_2021_plant_rate_proxy', 'egrid_2021_unit_heat_proxy'}]
        for pollutant, rate in {'NOx': region['SRNOXRTA'], 'SO2': region['SRSO2RTA'],
                                'NH3': total * 2000 / generation}.items():
            nh3 = pollutant == 'NH3'
            records.append({
                'subregion': code, 'subregion_name': region['SRNAME'],
                'pollutant': pollutant, 'fabric_pollutant': 'SOx' if pollutant == 'SO2' else pollutant,
                'source_year': '2023;2021' if nh3 and proxies else '2023',
                'source_file': f'{NEI_FILE};{NH3_FALLBACK_FILE};{EGRID_FILE}' if nh3 else EGRID_FILE,
                'source_sheet': 'FF10_POINT;2021 NH3 Plant-level Data;2021 NH3 Unit-level Data;UNT23;PLNT23;SRL23' if nh3 else 'SRL23',
                'source_field': 'ANN_VALUE;PLNH3RTA;NH3AN;HTIAN;ELCALLOC;SRNGENAN' if nh3 else {'NOx': 'SRNOXRTA', 'SO2': 'SRSO2RTA'}[pollutant],
                'capacity_mw': CAPACITY_MW, 'average_load_fraction': AVERAGE_LOAD,
                'hours_per_year': HOURS_PER_YEAR, 'annual_energy_mwh': ANNUAL_ENERGY_MWH,
                'rate_lb_per_mwh': rate, 'rate_g_per_kwh': rate * KG_PER_LB,
                'annual_emissions_kg': rate * ANNUAL_ENERGY_MWH * KG_PER_LB,
                'subregion_generation_mwh': generation,
                'nh3_nei_plants': sum(r['nh3_source'] == 'nei_2023' for r in selected) if nh3 else '',
                'nh3_proxy_plants': len(proxies) if nh3 else '',
                'nh3_unresolved_zero_plants': sum(r['nh3_source'] == 'unresolved' for r in selected) if nh3 else '',
                'nh3_proxy_generation_fraction': sum(max(0, r['generation_mwh']) for r in proxies) / generation if nh3 else '',
                'notes': ('2023 NEI reported generation-process totals; CHP electricity allocation; '
                          '2021 plant-rate or unit heat proxies; see plant audit; '
                          'unresolved plants assigned zero NH3; unreported processes may remain missing') if nh3 else (
                              'SO2 used as proxy for FABRIC SOx' if pollutant == 'SO2' else ''),
            })
    return records


def write_csv(path, rows):
    """Write a nonempty table with its first row defining the CSV columns."""
    if not rows:
        raise ValueError('Cannot write an empty table')
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def main(argv=None):
    """Prepare subregion emissions inputs, plant audit, and provenance metadata."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', type=Path, default=Path(__file__).resolve().parents[1] / 'data')
    args = parser.parse_args(argv)
    data = args.data_dir
    egrid = data / 'raw/egrid' / EGRID_FILE
    supplement = data / 'raw/egrid' / NH3_FALLBACK_FILE
    nei = data / 'raw/nei' / NEI_FILE
    try:
        regions, plants, units = load_egrid(egrid)
        fallback, crosswalk = load_nh3_fallback(supplement)
        print('Reading 2023 NEI NH3 records (streaming the point archive)...', file=sys.stderr)
        observed, methods, counts = match_nei_nh3(read_nei_nh3(nei), plants, units, crosswalk)
        reviewed_path = data / 'processed/fabric_nh3_recovery/verified_local_2023_nh3_processes.csv'
        if not reviewed_path.exists():
            print(f'warning: reviewed FRS process extract not found: {reviewed_path}; '
                  'additional matches will be unavailable', file=sys.stderr)
        else:
            for code, mass in load_reviewed_frs_processes(reviewed_path, plants).items():
                # A plant already matched by the core process join must not be double counted.
                if code not in observed:
                    observed[code] = mass
                    methods[code].add('reviewed_frs_electric_generation_process')
        heat_proxies = load_heat_proxies(egrid, supplement, plants)
        audit = build_nh3(plants, observed, methods, fallback, heat_proxies)
        output_dir = data / 'processed'
        write_csv(output_dir / 'fabric_nh3_plant_audit.csv', audit)
        coverage = {
            code: {
                'plants': len(selected := [r for r in audit if r['subregion'] == code]),
                'nei_plants': sum(r['nh3_source'] == 'nei_2023' for r in selected),
                'proxy_plants': sum(r['nh3_source'] in {'egrid_2021_plant_rate_proxy', 'egrid_2021_unit_heat_proxy'} for r in selected),
                'unresolved_plants': [r['plant_code'] for r in selected if r['nh3_source'] == 'unresolved'],
            } for code in sorted(regions)
        }
        (output_dir / 'fabric_nh3_coverage.json').write_text(json.dumps(coverage, indent=2) + '\n')
        records = prepare_inputs(regions, audit)
        output = output_dir / 'fabric_subregion_inputs.csv'
        write_csv(output, records)
        metadata = {
            'reference_year': 2023, 'geography': '22 CONUS eGRID subregions',
            'nh3_policy': 'NEI 2023 then draft 2021 plant-rate proxy or matched-unit heat proxy; unresolved plant NH3 set to zero',
            'nei_matching': counts,
            'reviewed_frs_process_sha256': hashlib.sha256(reviewed_path.read_bytes()).hexdigest() if reviewed_path.exists() else None,
            'nh3_coverage': coverage,
            'sources': {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in (egrid, nei, supplement)},
            'input_sha256': hashlib.sha256(output.read_bytes()).hexdigest(),
            'plant_audit_sha256': hashlib.sha256((output_dir / 'fabric_nh3_plant_audit.csv').read_bytes()).hexdigest(),
            'caveats': ['Generation-based; inter-subregion imports and line losses are not modeled',
                        'Historical EIS unit crosswalk; matched NEI inventories can omit unreported processes',
                        'Unresolved plants are assigned zero NH3; this can underestimate emissions and OBI',
                        'Zero combustion heat is treated as no combustion NH3, except geothermal',
                        'Draft 2021 unit-heat and plant-rate fallbacks are estimates, not 2023 NH3 observations'],
        }
        output.with_suffix('.metadata.json').write_text(json.dumps(metadata, indent=2) + '\n')
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        parser.exit(2, f'Cannot prepare FABRIC inputs: {error}\n')
    print(f'{len(regions)} subregions × 3 pollutants -> {output}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
