#!/usr/bin/env python3
"""Migrate heating config stored in InfluxDB to the current schema.

Checks the latest `config` point of each migrated section and fills/normalizes
only values that are still in the old format:

- rooms: ensures enabled/close_margin/override fields exist, zigbee is a list,
  Kuchnia/Sypialnia are disabled and Salon has both valves (Salon + Jadalnia);
- controller: ensures podiff/jodiff are modifier tables (small °C offsets)
  instead of old absolute boiler temperatures, and valve_off_temp is 5°C
  instead of the old 16°C;
- manual: ensures the manual override section exists with defaults.

Existing custom values are preserved. The script is idempotent and uses only
the standard library + InfluxDB 1.x HTTP API.

Usage:
    python3 migrate_influx.py                 # check and apply
    python3 migrate_influx.py --dry-run       # only show what would change
    python3 migrate_influx.py --url http://192.168.0.230:8086 --db heat
"""

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_URL = 'http://192.168.0.230:8086'
DEFAULT_DB = 'heat'

ROOM_GENERIC_DEFAULTS = {
    'enabled': True,
    'close_margin': 1.0,
    'override': 'auto',
    'override_until': 0.0,
    'override_reason': '',
}

ROOM_DEFAULTS = {
    'Jozef': {
        'measurement': 'esp/tem', 'value_name': 'value',
        'zigbee': ['0xa4c138ad1d132790'], 'enabled': True,
        'close_margin': 0.5, 'override': 'auto',
        'override_until': 0.0, 'override_reason': '',
    },
    'Kuchnia': {
        'measurement': 'esp/kuchnia', 'value_name': 'value',
        'zigbee': ['0xa4c138d0aa4d2b86'], 'enabled': False,
        'close_margin': 1.0, 'override': 'auto',
        'override_until': 0.0, 'override_reason': '',
    },
    'Salon': {
        'measurement': 'rpi_temperatura', 'value_name': 'celsius',
        'zigbee': ['0xa4c1384e6bcc60c6', '0xa4c13818b181eda9'],
        'enabled': True, 'close_margin': 1.5, 'override': 'auto',
        'override_until': 0.0, 'override_reason': '',
    },
    'Sypialnia': {
        'measurement': 'esp/sypialnia', 'value_name': 'value',
        'zigbee': ['0x94deb8fffe2e751a'], 'enabled': False,
        'close_margin': 1.0, 'override': 'auto',
        'override_until': 0.0, 'override_reason': '',
    },
}

PODIFF_DEFAULT = {'-0.1': 2, '-0.2': 5, '-0.5': 10}
JODIFF_DEFAULT = {'-0.1': 2, '-0.2': 5, '-0.5': 10}
VALVE_OFF_TEMP_DEFAULT = 5.0
MANUAL_DEFAULTS = {
    'mode': 'auto',
    'until': 0.0,
    'reason': '',
    'boost_settemp': 55.0,
}
ROOM_OPTIONAL_FIELDS = (
    'enabled', 'close_margin', 'override', 'override_until', 'override_reason'
)


def _query_latest(args, section):
    query = ("SELECT * FROM \"config\" WHERE \"section\" = '"
             + section.replace("'", "\\'") + "' ORDER BY time DESC LIMIT 1")
    params = {'db': args.db, 'q': query}
    if args.user:
        params['u'] = args.user
    if args.password:
        params['p'] = args.password
    url = args.url.rstrip('/') + '/query?' + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            data = json.loads(response.read().decode())
    except urllib.error.URLError as exc:
        raise RuntimeError(f'InfluxDB query failed: {exc}') from exc
    results = data.get('results') or []
    if not results:
        return None
    series = results[0].get('series') or []
    if not series:
        return None
    columns = series[0].get('columns') or []
    values = series[0].get('values') or []
    if not values:
        return None
    point = dict(zip(columns, values[0]))
    point.pop('time', None)
    point.pop('section', None)
    # InfluxQL SELECT * returns columns for every field key in the measurement,
    # with nulls for fields not present in this point; drop those.
    return {key: value for key, value in point.items() if value is not None}


def _escape_tag(value):
    return (str(value).replace('\\', '\\\\').replace(' ', '\\ ')
            .replace(',', '\\,').replace('=', '\\='))


def _escape_field_key(key):
    return (str(key).replace('\\', '\\\\').replace(' ', '\\ ')
            .replace(',', '\\,').replace('=', '\\='))


def _lp_value(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return repr(value)
    return json.dumps(str(value), ensure_ascii=False)


def _write_point(args, section, fields):
    field_parts = []
    for key, value in fields.items():
        if value is None:
            continue
        field_parts.append(f'{_escape_field_key(key)}={_lp_value(value)}')
    body = (f'config,section={_escape_tag(section)} '
            + ','.join(field_parts) + '\n').encode()
    params = {'db': args.db}
    if args.user:
        params['u'] = args.user
    if args.password:
        params['p'] = args.password
    url = args.url.rstrip('/') + '/write?' + urllib.parse.urlencode(params)
    request = urllib.request.Request(
        url, data=body, method='POST',
        headers={'Content-Type': 'text/plain; charset=utf-8'})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            if response.status not in (200, 204):
                raise RuntimeError(f'InfluxDB write returned {response.status}')
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors='replace')
        raise RuntimeError(f'InfluxDB write failed: {exc}: {detail}') from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f'InfluxDB write failed: {exc}') from exc


def _loads_object(raw):
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        return json.loads(raw) if raw.strip() else {}
    raise ValueError('expected JSON object')


def _normalize_valves(value):
    if isinstance(value, str):
        parts = value.replace(';', ',').split(',')
        return [part.strip() for part in parts if part.strip()]
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'on')
    return bool(value)


def _normalize_room(data):
    result = dict(data)
    result['enabled'] = _as_bool(result.get('enabled', True))
    try:
        result['close_margin'] = float(result.get('close_margin', 1.0))
    except (TypeError, ValueError):
        result['close_margin'] = 1.0
    result['override'] = str(result.get('override', 'auto') or 'auto').strip().lower() or 'auto'
    try:
        result['override_until'] = float(result.get('override_until', 0.0) or 0.0)
    except (TypeError, ValueError):
        result['override_until'] = 0.0
    reason = result.get('override_reason', '')
    result['override_reason'] = '' if reason is None else str(reason)
    result['zigbee'] = _normalize_valves(result.get('zigbee'))
    return result


def migrate_rooms(args, stored):
    """Return (changed_fields, descriptions) or (None, []) when up to date."""
    stored = stored or {}
    raw_rooms = {}
    for room, raw in stored.items():
        try:
            raw_rooms[room] = _loads_object(raw)
        except (TypeError, ValueError):
            raw_rooms[room] = {}

    target_fields = {}
    descriptions = []
    changed = False
    all_rooms = list(ROOM_DEFAULTS.keys())
    for room in raw_rooms:
        if room not in all_rooms:
            all_rooms.append(room)

    for room in all_rooms:
        defaults = dict(ROOM_GENERIC_DEFAULTS)
        defaults.update(ROOM_DEFAULTS.get(room, {}))
        existing = raw_rooms.get(room)
        if existing is None:
            new = dict(defaults)
            new['zigbee'] = _normalize_valves(defaults.get('zigbee', []))
            new = _normalize_room(new)
            descriptions.append(f'{room}: added room with defaults')
            changed = True
        else:
            old_schema = ('zigbee' not in existing
                          or not isinstance(existing.get('zigbee'), list)
                          or any(field not in existing for field in ROOM_OPTIONAL_FIELDS))
            new = dict(existing)
            for field in ('measurement', 'value_name'):
                if field not in new and field in defaults:
                    new[field] = defaults[field]
            valves = _normalize_valves(new.get('zigbee', defaults.get('zigbee', [])))
            # During the first migration extend the old single Salon valve with
            # the dining-room valve (Salon + Jadalnia share one room sensor).
            if (old_schema and room == 'Salon' and defaults.get('zigbee')
                    and len(valves) < len(defaults['zigbee'])
                    and set(valves).issubset(set(defaults['zigbee']))):
                valves = list(defaults['zigbee'])
            new['zigbee'] = valves
            for field in ROOM_OPTIONAL_FIELDS:
                if field not in new:
                    new[field] = defaults.get(field, ROOM_GENERIC_DEFAULTS[field])
            new = _normalize_room(new)
            if new != existing:
                added = [field for field in new if field not in existing]
                changed_keys = [field for field in new
                                if field in existing and new[field] != existing[field]]
                detail = ', '.join(
                    ([f'+{field}' for field in added]
                     + [f'{field}={new[field]!r}' for field in changed_keys]))
                descriptions.append(f'{room}: {detail}')
                changed = True
        target_fields[room] = json.dumps(new, sort_keys=True)

    if not changed:
        return None, []
    return target_fields, descriptions


def _is_modifier_table(raw):
    try:
        table = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return False
    if not isinstance(table, dict) or not table:
        return False
    for threshold, modifier in table.items():
        try:
            float(threshold)
            value = float(modifier)
        except (TypeError, ValueError):
            return False
        # Old podiff/jodiff stored absolute boiler temperatures (40-65 °C);
        # the new schema stores small offsets like 2/5/10 °C.
        if abs(value) > 20:
            return False
    return True


def migrate_controller(args, stored):
    stored = stored or {}
    new = dict(stored)
    descriptions = []
    valve_off = new.get('valve_off_temp')
    try:
        legacy_valve_off = valve_off is None or float(valve_off) == 16.0
    except (TypeError, ValueError):
        legacy_valve_off = valve_off is None
    if legacy_valve_off:
        new['valve_off_temp'] = VALVE_OFF_TEMP_DEFAULT
        descriptions.append(
            f'valve_off_temp: {valve_off!r} -> {VALVE_OFF_TEMP_DEFAULT}')
    if not _is_modifier_table(new.get('podiff')):
        new['podiff'] = json.dumps(PODIFF_DEFAULT, sort_keys=True)
        descriptions.append('podiff: absolute values -> modifier defaults '
                            + json.dumps(PODIFF_DEFAULT, sort_keys=True))
    if not _is_modifier_table(new.get('jodiff')):
        new['jodiff'] = json.dumps(JODIFF_DEFAULT, sort_keys=True)
        descriptions.append('jodiff: absolute values -> modifier defaults '
                            + json.dumps(JODIFF_DEFAULT, sort_keys=True))
    if not descriptions and stored:
        return None, []
    return new, descriptions


def migrate_manual(args, stored):
    stored = stored or {}
    new = dict(stored)
    changed = False
    for key, value in MANUAL_DEFAULTS.items():
        if key not in new:
            new[key] = value
            changed = True
    if not stored:
        changed = True
    if not changed:
        return None, []
    return new, ['manual: missing defaults filled (mode=auto, until=0, boost_settemp=55)']


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default=DEFAULT_URL, help='InfluxDB URL')
    parser.add_argument('--db', default=DEFAULT_DB, help='InfluxDB database')
    parser.add_argument('--user', default=None, help='InfluxDB user (optional)')
    parser.add_argument('--password', default=None, help='InfluxDB password (optional)')
    parser.add_argument('--dry-run', action='store_true',
                        help='only show what would change, do not write')
    args = parser.parse_args(argv)

    migrations = (
        ('rooms', migrate_rooms),
        ('controller', migrate_controller),
        ('manual', migrate_manual),
    )
    all_descriptions = []
    try:
        for section, migrate in migrations:
            stored = _query_latest(args, section)
            new_fields, descriptions = migrate(args, stored)
            if new_fields is None:
                print(f'[{section}] already up to date')
                continue
            print(f'[{section}] migration needed:')
            for description in descriptions:
                print(f'  - {description}')
            all_descriptions.extend(descriptions)
            if args.dry_run:
                print(f'[{section}] dry-run: not writing')
            else:
                _write_point(args, section, new_fields)
                print(f'[{section}] written to InfluxDB')
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 1

    if not all_descriptions:
        print('Nothing to migrate.')
    elif args.dry_run:
        print('Dry-run complete; no changes written.')
    else:
        print('Migration complete.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
