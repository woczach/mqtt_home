"""Tool implementations for the heating agent.

The agent does exactly what the `frontend` container does: it talks to the
frontend REST API (Flask, port 5002) over HTTP instead of touching MQTT or
InfluxDB directly. Config is read with `GET /api/config`, written (validated +
persisted to InfluxDB) with `PUT /api/config`, and live state is read with
`GET /api/status`.

The controller (`z2m_monitor.py`) reloads config from InfluxDB every loop and
applies it to the boiler/valves, so the agent never fights it — it only steers
the config, exactly like the frontend UI does.
"""

import os
import time

import requests

BASE_URL = os.environ.get('FRONTEND_URL', 'http://192.168.0.230:5002').rstrip('/')

# This installation's rooms and schedule periods (libs/config.py).
ROOMS = ('Jozef', 'Kuchnia', 'Salon', 'Sypialnia')
PERIODS = ('Morning', 'Day', 'Evening', 'Night')

# Safety limits (also enforced by the frontend/config validation).
WATER_MIN, WATER_MAX = 30.0, 60.0
BOOST_MIN, BOOST_MAX = 40.0, 75.0
ROOM_MIN, ROOM_MAX = 15.0, 28.0


def _get(path):
    resp = requests.get(f'{BASE_URL}{path}', timeout=20)
    resp.raise_for_status()
    return resp.json()


def _put_config(section, values):
    resp = requests.put(f'{BASE_URL}/api/config',
                        json={'section': section, 'values': values}, timeout=20)
    body = resp.json() if resp.content else {}
    if resp.status_code >= 400:
        return {'ok': False, 'errors': body.get('errors') or body.get('error')}
    return {'ok': True, 'config': body}


def _resolve_room(name):
    target = str(name).strip().lower()
    for room in ROOMS:
        if room.lower() == target or room.lower().startswith(target):
            return room
    return None


def _to_minutes(hhmm):
    try:
        hour, minute = str(hhmm).strip().split(':')
        return int(hour) * 60 + int(minute)
    except (ValueError, AttributeError):
        return 0


def _current_period(schedule):
    """Mirror of libs.config.schedule_for_now, computed from the live schedule."""
    now = time.localtime()
    now_min = now.tm_hour * 60 + now.tm_min
    segments = (
        ('Morning', 'MorningHour', 'DayHour'),
        ('Day', 'DayHour', 'EveningHour'),
        ('Evening', 'EveningHour', 'NightHour'),
        ('Night', 'NightHour', 'MorningHour'),
    )
    for name, start_key, end_key in segments:
        start = _to_minutes(schedule.get(start_key, '00:00'))
        end = _to_minutes(schedule.get(end_key, '00:00'))
        if start <= end:
            if start <= now_min <= end:
                return name
        elif now_min >= start or now_min <= end:
            return name
    return 'Night'


# --- Tools the LLM can call -------------------------------------------------

def get_status():
    """Current state: room temps, boiler values, water and manual override."""
    return _get('/api/status')


def get_config():
    """Full merged config (schedule, controller, water, manual, rooms)."""
    return _get('/api/config')


def turn_boiler_off(minutes=0, reason=''):
    """Block the boiler (manual mode 'off'). minutes=0 -> until turned back on."""
    minutes = int(minutes or 0)
    until = time.time() + minutes * 60 if minutes > 0 else 0.0
    result = _put_config('manual', {
        'mode': 'off', 'until': until, 'reason': str(reason or ''),
    })
    if result.get('ok'):
        result['message'] = ('boiler OFF for %d min' % minutes if minutes > 0
                             else 'boiler OFF until turned back on')
    return result


def turn_boiler_on():
    """Clear the manual override -> controller returns to automatic control."""
    result = _put_config('manual', {
        'mode': 'auto', 'until': 0.0, 'reason': '',
    })
    if result.get('ok'):
        result['message'] = 'manual override cleared; back to automatic control'
    return result


def boost_heating(minutes=30, settemp=None, reason=''):
    """Force heating (manual mode 'boost') to at least `settemp` for `minutes`."""
    minutes = int(minutes or 30)
    if settemp is None:
        try:
            settemp = float(_get('/api/config').get('manual', {}).get('boost_settemp', 55.0))
        except Exception:
            settemp = 55.0
    settemp = float(settemp)
    if not (BOOST_MIN <= settemp <= BOOST_MAX):
        return {'ok': False, 'errors': f'settemp must be {BOOST_MIN}-{BOOST_MAX} °C'}
    until = time.time() + minutes * 60
    result = _put_config('manual', {
        'mode': 'boost', 'until': until,
        'boost_settemp': settemp, 'reason': str(reason or ''),
    })
    if result.get('ok'):
        result['message'] = f'boiler BOOST to >= {settemp:.0f} °C for {minutes} min'
    return result


def set_water_temp(temp, minutes=60):
    """Raise the hot-water (DHW) setpoint for `minutes` via the water override."""
    temp = float(temp)
    minutes = int(minutes or 60)
    if not (WATER_MIN <= temp <= WATER_MAX):
        return {'ok': False, 'errors': f'temp must be {WATER_MIN}-{WATER_MAX} °C'}
    until = time.time() + minutes * 60
    result = _put_config('water', {'override_temp': temp, 'override_until': until})
    if result.get('ok'):
        result['message'] = f'hot water set to {temp:.0f} °C for {minutes} min'
    return result


def set_room_temperature(room, temp, period=None):
    """Set a room's setpoint for the current (or given) schedule period."""
    room = _resolve_room(room)
    if room is None:
        return {'ok': False, 'errors': f'unknown room; use one of {list(ROOMS)}'}
    temp = float(temp)
    if not (temp == 0.0 or (ROOM_MIN <= temp <= ROOM_MAX)):
        return {'ok': False, 'errors': f'temp must be 0 (off) or {ROOM_MIN}-{ROOM_MAX} °C'}
    if period is None:
        schedule = _get('/api/config').get('schedule', {})
        period = _current_period(schedule)
    else:
        period = str(period).strip().capitalize()
        if period not in PERIODS:
            return {'ok': False, 'errors': f'period must be one of {list(PERIODS)}'}
    result = _put_config('schedule', {f'{room}{period}Hour': temp})
    if result.get('ok'):
        if temp == 0.0:
            result['message'] = f'{room} turned off (period {period})'
        else:
            result['message'] = f'{room} setpoint -> {temp:.1f} °C (period {period})'
    return result


def clear_overrides():
    """Return everything to automatic: clear manual + water override."""
    r1 = _put_config('manual', {'mode': 'auto', 'until': 0.0, 'reason': ''})
    r2 = _put_config('water', {'override_until': 0.0})
    ok = bool(r1.get('ok') and r2.get('ok'))
    return {'ok': ok, 'message': 'overrides cleared; controller is back to automatic'}


TOOL_REGISTRY = {
    'get_status': get_status,
    'get_config': get_config,
    'turn_boiler_off': turn_boiler_off,
    'turn_boiler_on': turn_boiler_on,
    'boost_heating': boost_heating,
    'set_water_temp': set_water_temp,
    'set_room_temperature': set_room_temperature,
    'clear_overrides': clear_overrides,
}
