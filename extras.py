"""Values worked out from the data Drop devices report (totals, alarms, counters).

How the plugin is organised (see also drop.py):
  drop.py    - the MQTT connection, the Drop hub/device nodes and the controller.
  extras.py  - the "virtual" nodes (Water Use, Water Watch, Water History, UV Filter)
               and the Extras class that feeds them from what the devices report.
  Files kept in the plugin folder: ddevices.json (devices seen), dmap.json (topic map),
  dstate.json and dextra.json (running totals, history, service dates).
"""
import datetime
import json
import os
import time

import udi_interface

LOGGER = udi_interface.LOGGER


def good_number(value):
    """True when value is a real number the eisy will accept (not None, NaN or infinity)."""
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return value == value and value not in (float('inf'), float('-inf'))
    return isinstance(value, str)


class SafeNode(udi_interface.Node):
    """A node that never sends the eisy a value it rejects.

    Drop devices sometimes report null or NaN. The eisy answers those with
    "expected number, received NaN", so they are skipped and logged at debug level.
    """

    def setDriver(self, driver, value, *args, **kwargs):
        if not good_number(value):
            LOGGER.debug('{}: skipped bad value {!r} for {}'.format(getattr(self, 'address', '?'), value, driver))
            return None
        return super().setDriver(driver, value, *args, **kwargs)

extraFile = './dextra.json'
USE, WATCH, HIST, UV = 'DROPUSE', 'DROPWTCH', 'DROPHIST', 'DROPUV'
virtualDefs = (USE, WATCH, HIST, UV)

# custom parameter: default
SETTINGS = {
    'water_cost': 0.0,          # price per 1,000 gallons
    'run_alarm_minutes': 30.0,
    'low_pressure': 40.0,       # PSI
    'overnight_start': 1.0,     # hour, 0-23
    'overnight_end': 5.0,
    'freeze_temp': 38.0,        # degrees F
    'cartridge_warn': 10.0,     # percent left
    'low_battery': 20.0,
    'stale_hours': 24.0,
    'salt_stale_hours': 720.0,  # the salt sensor only talks when its salt level changes
    'overnight_limit': 30.0,    # gallons overnight that suggests a slow leak
    'high_use_percent': 150.0,  # today as a percent of average
    'away_limit': 10.0,         # gallons used while Away
    'auto_shutoff_minutes': 0.0,  # 0 = never shut the water off
    'service_interval_days': 365.0,
}

# service dates, blank until the owner enters one
# checkboxes on the Configuration page
CHECKBOXES = [{'name': 'has_uv_filter', 'title': 'I have a UV filter', 'type': 'BOOLEAN', 'defaultValue': False,
               'desc': 'Check to add the UV Filter device with its yearly bulb reminder'}]
DATES = ('filter_service_date', 'softener_service_date', 'ro_service_date', 'uv_service_date')
serviceKeys = {'DROPFILT': 'filter_service_date', 'DROPSOFT': 'softener_service_date', 'DROPRO': 'ro_service_date',
               UV: 'uv_service_date'}


def date_key(name):
    """The Configuration page line that holds one device's last service date."""
    return 'Service date - {}'.format(name)


def parse_date(text):
    for pattern in ('%Y-%m-%d', '%m/%d/%Y', '%m-%d-%Y'):
        try:
            return datetime.datetime.strptime(str(text).strip(), pattern).date()
        except ValueError:
            pass
    return None


def _d(driver, value, uom):
    return {'driver': driver, 'value': value, 'uom': uom}


def _service(first):
    # last service date, days since, days until due, due, next due date
    a, b, c, d, e = ['GV%d' % (first + i) for i in range(5)]
    return [_d(a, 0, 56), _d(b, -1, 10), _d(c, 0, 10), _d(d, 0, 25), _d(e, 0, 56)]


# drivers added to the device classes that already exist
DRIVERS = {
    'DROPCTRL': [_d('GV4', 0, 51), _d('GV5', 0, 25), _d('GV6', 0, 25), _d('GV7', 0, 25), _d('GV8', -1, 10), _d('GV9', 0, 56)],
    'DROPSOFT': [_d('GV3', -1, 10), _d('GV4', 0, 56), _d('GV5', 0, 69), _d('GV6', -1, 10)] + _service(8),
    'DROPFILT': _service(8),
    'DROPSALT': [_d('GV1', -1, 10), _d('GV2', 0, 10)],
    'DROPLEAK': [_d('GV1', 0, 25), _d('GV2', -1, 10)],
    'DROPRO': [_d('GV6', 0, 25), _d('GV7', 0, 51)] + _service(8),
    'DROPPC': [_d('GV3', 0, 56), _d('GV4', 0, 45), _d('GV5', 0, 25)],
    'DROPALRT': [_d('GV3', 0, 56), _d('GV4', 0, 45), _d('GV5', -1, 10), _d('GV6', 0, 56)],
}


class WaterUse(SafeNode):
    id = USE
    drivers = [
        _d('ST', 0, 69),      # used this month
        _d('GV1', 0, 69),     # this week
        _d('GV2', 0, 69),     # last month
        _d('GV3', 0, 69),     # this year
        _d('GV4', 0, 56),    # cost today
        _d('GV5', 0, 56),    # cost yesterday
        _d('GV6', 0, 56),    # cost this month
        _d('GV7', 0, 51),     # today compared with average
        _d('GV8', 0, 69),     # overnight use
        _d('GV9', 0, 45),     # longest run today
        _d('GV10', -1, 45),   # minutes since water ran
        _d('GV11', 0, 69),    # used while away today
        _d('GV12', 0, 69),    # projected this month
        _d('GV13', 0, 56),   # projected cost this month
        _d('GV14', 0, 69),    # average per day, last 7 days
        _d('GV15', 0, 69),    # highest day recorded
    ]

    def query(self, command=None):
        self.reportDrivers()

    commands = {'QUERY': query}


class WaterWatch(SafeNode):
    id = WATCH
    drivers = [
        _d('ST', 0, 25),      # running too long
        _d('GV1', 0, 25),     # low pressure
        _d('GV2', 0, 138),    # lowest pressure, 7 days
        _d('GV3', 0, 138),    # highest pressure, 7 days
        _d('GV4', 0, 25),     # possible slow leak
        _d('GV5', 0, 25),     # high use today
        _d('GV6', 0, 25),     # water used while away
        _d('GV7', 0, 56),     # automatic shutoffs
    ]

    def query(self, command=None):
        self.reportDrivers()

    commands = {'QUERY': query}


class WaterHistory(SafeNode):
    id = HIST
    # ST this year, GV1-GV12 January-December, then last year, average, highest, costs
    drivers = [_d('ST', 0, 69)] + [_d('GV%d' % i, 0, 69) for i in range(1, 16)] + [_d('GV16', 0, 56), _d('GV17', 0, 56)]

    def query(self, command=None):
        self.reportDrivers()

    commands = {'QUERY': query}


def serviced(self, command=None):
    """Mark Serviced Today button."""
    self.controller.extra.mark_serviced(self)


class UVFilter(SafeNode):
    id = UV
    drivers = [_d('ST', 1, 25)] + _service(1)

    def __init__(self, poly, primary, address, name, controller):
        super().__init__(poly, primary, address, name)
        self.controller = controller

    def query(self, command=None):
        self.reportDrivers()

    commands = {'QUERY': query, 'SERVICED': serviced}


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


CLASSES = (WaterUse, WaterWatch, WaterHistory, UVFilter)


class Extras:
    def __init__(self, controller):
        self.c = controller
        self.poly = controller.poly
        self.cfg = dict(SETTINGS)
        self.state = {'devices': [], 'nodes': {}}
        self.dirty = False
        self.saved = 0
        self.names_sent = None
        self.noticed = {}
        self.params = None          # the Configuration page, once it has loaded
        self.ran_before = os.path.exists(extraFile)
        self.hold_cost = False      # True for the one run that removes the old cost devices
        try:
            with open(extraFile) as f:
                self.state.update(json.load(f))
        except Exception:
            pass

    # ---- settings and storage
    def settings(self, params):
        for key, default in SETTINGS.items():
            raw = None if params is None else params.get(key)
            value = default
            if raw not in (None, ''):
                number = _num(raw)
                if number is None or number < 0:
                    self.poly.Notices[key] = 'Drop: {} must be a number, using {:g}'.format(key, default)
                else:
                    value = number
            self.cfg[key] = value
        self.params = None if params is None else dict(params)
        dated = [k for k in (self.params or {}) if str(k).startswith(date_key(''))]
        for key in list(DATES) + dated:
            raw = str((params or {}).get(key) or '').strip()
            day = parse_date(raw) if raw else None
            if raw and day is None:
                self.poly.Notices[key] = 'Drop: {} must look like 2026-08-01'.format(key)
            elif day and day > datetime.date.fromtimestamp(time.time()):
                self.poly.Notices[key] = 'Drop: {} is in the future'.format(key)
            self.cfg[key] = str(day) if day else ''

    def service_lines(self):
        """Give every device that needs yearly service its own date line, for what this owner has."""
        if self.params is None:
            return
        data, changed, used = dict(self.params), False, set()
        nodes = [n for n in list(self.poly.getNodes().values()) if n.id in serviceKeys]
        for node in nodes:
            key, old = date_key(node.name), serviceKeys[node.id]
            if key not in data:
                day = parse_date(data.get(old, '')) or parse_date(self.mem(node.address).get('serviced', ''))
                data[key], changed = str(day) if day else '', True
                if day:
                    used.add(old)
        # the older one-per-type lines give way to the per-device lines
        for old in DATES:
            if old in data and (old in used or not str(data[old]).strip()):
                del data[old]
                changed = True
        if changed:
            self.params = data
            self.c.Parameters.load(dict(data), True)

    def checkboxes(self, data):
        """True or False once the owner's choice is known; left alone when nothing was saved."""
        value = (data or {}).get('has_uv_filter') if isinstance(data, dict) else None
        if value is None:
            return
        self.cfg['has_uv_filter'] = str(value).strip().lower() in ('true', '1', 'yes', 'on')

    def save(self, force=False):
        now = time.time()
        if not self.dirty or (not force and now - self.saved < 60):
            return
        try:
            with open(extraFile + '.tmp', 'w') as f:
                json.dump(self.state, f)
            os.replace(extraFile + '.tmp', extraFile)
            self.dirty, self.saved = False, now
        except Exception as ex:
            LOGGER.error('failed saving Drop history {}'.format(ex))

    def mem(self, address):
        return self.state['nodes'].setdefault(address, {})

    # ---- one-time upgrade from 2.0.0 and 2.0.1
    def rebuild_cost_devices(self, hubs):
        """Those versions made Water Use and Water History with eisy's dollar unit, which prints
        $ after the number and stays for as long as the device exists. Remove them once and
        restart: the next start adds them again. True when a restart is needed."""
        step = self.state.get('cash')
        if step == 'done':
            return False
        hubs = sorted(hubs)
        rebuild = step is None and self.ran_before and bool(hubs)
        if rebuild:
            LOGGER.warning('Drop: rebuilding Water Use and Water History once to fix the dollar display')
            for hub in hubs:
                self.poly.delNode(hub[:13] + 'u')
                self.poly.delNode(hub[:13] + 'h')
            self.hold_cost = True
            self.poly.Notices['cash'] = ('Drop rebuilt Water Use and Water History to fix how dollars show. '
                                         'Your totals are kept. If you had filed those two devices in a '
                                         'folder, move them back.')
        self.state['cash'] = 'removed' if rebuild else 'done'
        self.dirty = True
        self.save(force=True)
        return rebuild

    # ---- extra nodes and device names
    def nodes_changed(self):
        """Add the Water Use and Water Watch nodes for each hub and refresh device names."""
        for address, node in list(self.poly.getNodes().items()):
            if node.id != 'DROPHUB':
                continue
            for cls, suffix, name in ((WaterUse, 'u', 'Water Use'), (WaterWatch, 'w', 'Water Watch'),
                                      (WaterHistory, 'h', 'Water History')):
                child = address[:13] + suffix
                if self.hold_cost and cls in (WaterUse, WaterHistory):
                    continue
                if self.poly.getNode(child) is None:
                    self.poly.addNode(cls(self.poly, self.c.address, child, name))
        # the UV light is only for owners who say they have one
        hubs = [a for a, n in list(self.poly.getNodes().items()) if n.id == 'DROPHUB']
        if hubs:
            child = sorted(hubs)[0][:13] + 'v'
            if self.cfg.get('has_uv_filter') is True:
                if self.poly.getNode(child) is None:
                    self.poly.addNode(UVFilter(self.poly, self.c.address, child, 'UV Filter', self.c))
            elif self.cfg.get('has_uv_filter') is False and self.poly.getNode(child) is not None:
                self.poly.delNode(child)
                self.state['nodes'].pop(child, None)
                self.dirty = True
        self.send_names()

    def physical(self):
        return [(a, n) for a, n in list(self.poly.getNodes().items())
                if a != self.c.address and n.id not in virtualDefs]

    def index(self, address):
        """Stable number for a device, used to show its name in a property."""
        if address is None:
            return 0
        known = self.state['devices']
        if address not in known:
            known.append(address)
            self.dirty = True
        return known.index(address) + 1

    def send_names(self):
        for address, _ in sorted(self.physical()):
            self.index(address)
        names = {'0': 'None'}
        for i, address in enumerate(self.state['devices'], 1):
            node = self.poly.getNode(address)
            names[str(i)] = node.name if node is not None else 'Removed device'
        if names == self.names_sent:
            return
        try:
            self.poly.updateJsonProfile({'editors': [{'id': 'DEVNAME', 'ranges': [
                {'uom': '25', 'min': 0, 'max': len(names) - 1, 'names': names}]}]})
            self.names_sent = names
        except Exception as ex:
            LOGGER.error('failed sending device names {}'.format(ex))

    # ---- incoming data
    def on_data(self, node, data, now=None):
        now = now or time.time()
        handler = {'DROPHUB': self._hub, 'DROPSOFT': self._softener, 'DROPSALT': self._salt,
                   'DROPPC': self._pump, 'DROPALRT': self._alert, 'DROPLEAK': self._leakdet,
                   'DROPRO': self._ro}.get(node.id)
        if 'leak' in data:
            self._leak(node, bool(data['leak']), now)
        if handler:
            handler(node, data, now)
        self.save()

    def _leak(self, node, wet, now):
        m = self.mem(node.address)
        if wet and not m.get('wet'):
            self.state['last_leak'] = [node.address, now]
            m['leak_at'] = now
            self.dirty = True
        if m.get('wet') != wet:
            m['wet'] = wet
            self.dirty = True

    def _hub(self, node, data, now):
        m = self.mem(node.address)
        today = str(datetime.date.fromtimestamp(now))
        if 'pMode' in data:
            m['mode'] = data['pMode']
        if 'avgUsed' in data:
            m['avg'] = _num(data['avgUsed'])
        used = _num(data.get('usedToday'))
        if used is not None:
            days = m.setdefault('days', {})
            prev = days.get(today)
            days[today] = max(used, prev or 0)
            if prev is None and m.get('seen_day'):
                delta = used          # first report of a new day
            elif prev is None:
                delta = 0             # first report ever: do not guess when it was used
            else:
                delta = max(used - prev, 0)
            m['seen_day'] = True
            if delta:
                self._add_use(m, delta, now)
            for old in sorted(days)[:-800]:
                del days[old]
            self.dirty = True
        flow = _num(data.get('curFlow'))
        if flow is not None and flow > 0:
            m['ran'] = now
            self.dirty = True
        psi, low, high = _num(data.get('psi')), _num(data.get('psiLow')), _num(data.get('psiHigh'))
        readings = [v for v in (psi, low, high) if v]
        if readings:
            p = m.setdefault('psi', {})
            lo, hi = p.get(today, [readings[0], readings[0]])
            p[today] = [min([lo] + readings), max([hi] + readings)]
            for old in sorted(p)[:-7]:
                del p[old]
            self.dirty = True
        watch = self.poly.getNode(node.address[:13] + 'w')
        if watch is not None and psi:
            watch.setDriver('GV1', 1 if psi < self.cfg['low_pressure'] else 0, 25)
        self.refresh(node, now)

    def slow_leak(self, m, now):
        """Judged once the overnight window is over: a leak keeps running all night,
        a regeneration or backwash is one block of an hour or two."""
        limit = self.cfg['overnight_limit']
        key = m.get('night')
        if not limit or not key or m.get('night_use', 0) < limit:
            return False
        start, end = int(self.cfg['overnight_start']) % 24, int(self.cfg['overnight_end']) % 24
        hours = (end - start) % 24 or 24
        day = datetime.date(*map(int, key.split('-')))
        first = datetime.datetime(day.year, day.month, day.day, start).timestamp()
        last = first + hours * 3600
        if now < last or now > last + 86400:
            return False
        if len(m.get('night_hours', [])) < hours:
            return False
        for address, node in self.physical():
            if node.id == 'DROPSOFT':
                done = self.mem(address).get('regen_at')
                if done and first - 3600 <= done <= last + 3600:
                    return False
        return True

    def _add_use(self, m, gallons, now):
        stamp = datetime.datetime.fromtimestamp(now)
        start, end = int(self.cfg['overnight_start']) % 24, int(self.cfg['overnight_end']) % 24
        inside = start <= stamp.hour < end if start <= end else (stamp.hour >= start or stamp.hour < end)
        if inside:
            night = str((stamp - datetime.timedelta(hours=start)).date())
            if m.get('night') != night:
                m['night'], m['night_use'], m['night_hours'] = night, 0, []
            m['night_use'] = m.get('night_use', 0) + gallons
            if stamp.hour not in m.setdefault('night_hours', []):
                m['night_hours'].append(stamp.hour)
        if m.get('mode') == 'away':
            today = str(stamp.date())
            if m.get('away_day') != today:
                m['away_day'], m['away_use'] = today, 0
            m['away_use'] = m.get('away_use', 0) + gallons

    def _softener(self, node, data, now):
        m = self.mem(node.address)
        cap = _num(data.get('capacity'))
        if cap is None:
            return
        last = m.get('cap')
        if last is not None:
            if cap - last >= 50:      # capacity jumps back up when it regenerates
                m['regen_at'] = now
                month = datetime.date.fromtimestamp(now).strftime('%Y-%m')
                if m.get('regen_month') != month:
                    m['regen_month'], m['regens'] = month, 0
                m['regens'] = m.get('regens', 0) + 1
                m['since'] = 0
            elif cap < last:
                m['since'] = m.get('since', 0) + (last - cap)
        if last != cap:
            m['cap'] = cap
            self.dirty = True
        self.refresh(node, now)

    def _salt(self, node, data, now):
        if 'salt' not in data:
            return
        m = self.mem(node.address)
        low = bool(data['salt'])
        if low and not m.get('low'):
            m['low_since'] = now
        if not low and m.get('low'):
            m['added_at'] = now
        if m.get('low') != low:
            m['low'] = low
            self.dirty = True
        self.refresh(node, now)

    def _pump(self, node, data, now):
        if 'pump' not in data:
            return
        m = self.mem(node.address)
        running = bool(data['pump'])
        self._new_day(m, now)
        if running and not m.get('running'):
            m['on_at'] = now
            m['cycles'] = m.get('cycles', 0) + 1
            m['starts'] = [t for t in m.get('starts', []) if now - t < 600] + [now]
        if not running and m.get('running'):
            m['seconds'] = m.get('seconds', 0) + (now - m.get('on_at', now))
        m['running'] = running
        self.dirty = True
        self.refresh(node, now)

    def _alert(self, node, data, now):
        m = self.mem(node.address)
        if 'pwrOff' in data:
            out = bool(data['pwrOff'])
            if out and not m.get('out'):
                m['out_at'] = now
                m['outages'] = m.get('outages', 0) + 1
            if m.get('out') != out:
                m['out'] = out
                self.dirty = True
        if 'sens' in data:
            on = bool(data['sens'])
            if on and not m.get('on'):
                m['trip_at'] = now
                m['trips'] = m.get('trips', 0) + 1
            if m.get('on') != on:
                m['on'] = on
                self.dirty = True
        self.refresh(node, now)

    def _leakdet(self, node, data, now):
        temp = _num(data.get('temp'))
        if temp is not None:
            node.setDriver('GV1', 1 if temp <= self.cfg['freeze_temp'] else 0, 25)
        self.refresh(node, now)

    def _ro(self, node, data, now):
        m = self.mem(node.address)
        for key in ('cart1', 'cart2', 'cart3', 'tdsIn', 'tdsOut'):
            if _num(data.get(key)) is not None:
                m[key] = _num(data[key])
                self.dirty = True
        carts = [m[k] for k in ('cart1', 'cart2', 'cart3') if k in m]
        if carts:
            node.setDriver('GV6', 1 if min(carts) <= self.cfg['cartridge_warn'] else 0, 25)
        if m.get('tdsIn'):
            removed = 100.0 * (m['tdsIn'] - m.get('tdsOut', 0)) / m['tdsIn']
            node.setDriver('GV7', max(0, round(removed)), 51)

    # ---- service reminders
    def mark_serviced(self, node):
        key = serviceKeys.get(node.id)
        if not key:
            return
        today = str(datetime.date.fromtimestamp(time.time()))
        m = self.mem(node.address)
        m['serviced'] = today          # kept per device: two filters have their own dates
        self.dirty = True
        line = date_key(node.name)
        self.cfg[line] = today
        if self.params is not None:
            self.params[line] = today
            self.c.Parameters.load(dict(self.params), True)
        LOGGER.warning('{} marked as serviced {}'.format(node.name, today))
        self.refresh(node, time.time())
        self._controller(time.time())

    def _notice(self, node, due, undated=False):
        """Banner in eisy while a service is due, saying which button to press."""
        key = 'service_' + node.address
        if due:
            if node.id == UV:
                text = ('{}: the yearly bulb change is due. After you change the bulb, open {} '
                        'and press Bulb Changed Today.').format(node.name, node.name)
            else:
                text = ('{}: yearly service is due. After you service it, open {} '
                        'and press Mark Serviced Today.').format(node.name, node.name)
        elif undated:
            button = 'Bulb Changed Today' if node.id == UV else 'Mark Serviced Today'
            text = ('{}: to start its yearly reminder, enter the last service date on the Drop '
                    'Configuration page ("{}"), or press {} after you next service it.').format(
                        node.name, date_key(node.name), button)
        if due or undated:
            if self.noticed.get(key) != text:
                self.poly.Notices[key] = text
                self.noticed[key] = text
        elif self.noticed.pop(key, None):
            try:
                self.poly.Notices.delete(key)
            except AttributeError:
                self.poly.Notices.pop(key, None)

    def _service_values(self, node, m, now, first):
        a, b, c, d, e = ['GV%d' % (first + i) for i in range(5)]
        line = date_key(node.name)
        if self.params is not None and line in self.params:
            day = parse_date(self.params[line])          # the owner's page is the authority
        else:
            known = [parse_date(t) for t in (self.cfg.get(serviceKeys[node.id], ''), m.get('serviced', ''))]
            day = max([d for d in known if d], default=None)
        if day is None:
            since, left, due = -1, 0, 0
        else:
            since = (datetime.date.fromtimestamp(now) - day).days
            left = int(self.cfg['service_interval_days']) - since
            due = 1 if left <= 0 else 0
        coming = day + datetime.timedelta(days=int(self.cfg['service_interval_days'])) if day else None
        for driver, when in ((a, day), (e, coming)):
            value = when.year * 10000 + when.month * 100 + when.day if when else 0
            try:
                node.setDriver(driver, value, 56, text=str(when) if when else 'Not set')
            except TypeError:     # older udi_interface without display text
                node.setDriver(driver, value, 56)
        node.setDriver(b, since, 10)
        node.setDriver(c, left, 10)
        node.setDriver(d, due, 25)
        self._notice(node, due, day is None and self.params is not None)
        if due != int(m.get('due', 0)):
            node.reportCmd('DON' if due else 'DOF')
            m['due'] = due
            self.dirty = True

    # ---- values that change with time
    def _new_day(self, m, now):
        today = str(datetime.date.fromtimestamp(now))
        if m.get('day') != today:
            m['day'], m['cycles'], m['seconds'], m['longest'] = today, 0, 0, 0
            if m.get('running'):
                m['on_at'] = now
            self.dirty = True

    @staticmethod
    def _days(since, now):
        if not since:
            return -1
        return (datetime.date.fromtimestamp(now) - datetime.date.fromtimestamp(since)).days

    def refresh(self, node, now):
        m = self.mem(node.address)
        if node.id == 'DROPHUB':
            self._refresh_hub(node, m, now)
        elif node.id == 'DROPFILT':
            self._service_values(node, m, now, 8)
        elif node.id == 'DROPRO':
            self._service_values(node, m, now, 8)
        elif node.id == UV:
            node.setDriver('ST', 1, 25)
            self._service_values(node, m, now, 1)
        elif node.id == 'DROPSOFT':
            self._service_values(node, m, now, 8)
            node.setDriver('GV3', self._days(m.get('regen_at'), now), 10)
            month = datetime.date.fromtimestamp(now).strftime('%Y-%m')
            node.setDriver('GV4', m.get('regens', 0) if m.get('regen_month') == month else 0, 56)
            node.setDriver('GV5', round(m.get('since', 0)), 69)
            averages = [self.mem(a).get('avg') for a, n in self.physical() if n.id == 'DROPHUB']
            average = next((a for a in averages if a), None)
            left = round(m['cap'] / average, 1) if average and m.get('cap') is not None else -1
            node.setDriver('GV6', left, 10)
        elif node.id == 'DROPSALT':
            node.setDriver('GV1', self._days(m.get('added_at'), now), 10)
            node.setDriver('GV2', self._days(m.get('low_since'), now) if m.get('low') else 0, 10)
        elif node.id == 'DROPPC':
            self._new_day(m, now)
            seconds = m.get('seconds', 0) + (now - m.get('on_at', now) if m.get('running') else 0)
            node.setDriver('GV3', m.get('cycles', 0), 56)
            node.setDriver('GV4', int(seconds / 60), 45)
            starts = [t for t in m.get('starts', []) if now - t < 600]
            node.setDriver('GV5', 1 if len(starts) >= 6 else 0, 25)
        elif node.id == 'DROPALRT':
            node.setDriver('GV3', m.get('outages', 0), 56)
            node.setDriver('GV4', int((now - m['out_at']) / 60) if m.get('out') else 0, 45)
            node.setDriver('GV5', self._days(m.get('trip_at'), now), 10)
            node.setDriver('GV6', m.get('trips', 0), 56)
        elif node.id == 'DROPLEAK':
            node.setDriver('GV2', self._days(m.get('leak_at'), now), 10)

    def _refresh_hub(self, node, m, now):
        today = datetime.date.fromtimestamp(now)
        days = m.get('days', {})

        def total(first, last=None):
            return sum(v for k, v in days.items() if str(first) <= k <= str(last or today))

        month_start = today.replace(day=1)
        last_end = month_start - datetime.timedelta(days=1)
        week_start = today - datetime.timedelta(days=(today.weekday() + 1) % 7)   # Sunday
        rate = self.cfg['water_cost'] / 1000.0
        used = days.get(str(today), 0)

        # longest continuous run today
        self._new_day(m, now)
        since = self.c.flow_since.get(node.address)
        running = int((now - since) / 60) if since else 0
        if running > m.get('longest', 0):
            m['longest'] = running
            self.dirty = True

        use = self.poly.getNode(node.address[:13] + 'u')
        if use is not None:
            use.setDriver('ST', round(total(month_start)), 69)
            use.setDriver('GV1', round(total(week_start)), 69)
            use.setDriver('GV2', round(total(last_end.replace(day=1), last_end)), 69)
            use.setDriver('GV3', round(total(today.replace(month=1, day=1))), 69)
            use.setDriver('GV4', '%.2f' % round(used * rate, 2), 56)
            use.setDriver('GV5', '%.2f' % round(days.get(str(today - datetime.timedelta(days=1)), 0) * rate, 2), 56)
            use.setDriver('GV6', '%.2f' % round(total(month_start) * rate, 2), 56)
            use.setDriver('GV7', round(100.0 * used / m['avg']) if m.get('avg') else 0, 51)
            use.setDriver('GV8', round(m.get('night_use', 0)), 69)
            use.setDriver('GV9', m.get('longest', 0), 45)
            ran = m.get('ran')
            use.setDriver('GV10', int((now - ran) / 60) if ran else -1, 45)
            use.setDriver('GV11', round(m.get('away_use', 0)) if m.get('away_day') == str(today) else 0, 69)
            next_month = (month_start + datetime.timedelta(days=32)).replace(day=1)
            length = (next_month - month_start).days
            # project from the days actually recorded this month
            recorded = [k for k in days if k >= str(month_start)]
            projected = total(month_start) / len(recorded) * (length - today.day) + total(month_start) if recorded else 0
            use.setDriver('GV12', round(projected), 69)
            use.setDriver('GV13', '%.2f' % round(projected * rate, 2), 56)
            last7 = [v for k, v in days.items() if str(today - datetime.timedelta(days=7)) <= k < str(today)]
            use.setDriver('GV14', round(sum(last7) / len(last7)) if last7 else 0, 69)
            m['record'] = max(m.get('record', 0), used)
            use.setDriver('GV15', round(m['record']), 69)

        history = self.poly.getNode(node.address[:13] + 'h')
        if history is not None:
            months = {}
            for k, v in days.items():
                months[k[:7]] = months.get(k[:7], 0) + v
            this_year = {k: v for k, v in months.items() if k.startswith(str(today.year))}
            last_year = sum(v for k, v in months.items() if k.startswith(str(today.year - 1)))
            history.setDriver('ST', round(sum(this_year.values())), 69)
            for i in range(1, 13):
                history.setDriver('GV%d' % i, round(months.get('%d-%02d' % (today.year, i), 0)), 69)
            history.setDriver('GV13', round(last_year), 69)
            history.setDriver('GV14', round(sum(this_year.values()) / len(this_year)) if this_year else 0, 69)
            history.setDriver('GV15', round(max(this_year.values())) if this_year else 0, 69)
            history.setDriver('GV16', '%.2f' % round(sum(this_year.values()) * rate, 2), 56)
            history.setDriver('GV17', '%.2f' % round(last_year * rate, 2), 56)

        watch = self.poly.getNode(node.address[:13] + 'w')
        if watch is not None:
            limit = self.cfg['run_alarm_minutes']
            alarm = 1 if since and limit > 0 and now - since >= limit * 60 else 0
            if alarm != int(m.get('alarm', 0)):
                watch.reportCmd('DON' if alarm else 'DOF')
                m['alarm'] = alarm
                self.dirty = True
            watch.setDriver('ST', alarm, 25)
            watch.setDriver('GV4', 1 if self.slow_leak(m, now) else 0, 25)
            high = m.get('avg') and self.cfg['high_use_percent'] and used >= m['avg'] * self.cfg['high_use_percent'] / 100.0
            watch.setDriver('GV5', 1 if high else 0, 25)
            away = m.get('away_use', 0) if m.get('away_day') == str(today) else 0
            watch.setDriver('GV6', 1 if self.cfg['away_limit'] and away >= self.cfg['away_limit'] else 0, 25)
            shut = self.cfg['auto_shutoff_minutes']
            if shut > 0 and since and now - since >= shut * 60:
                if m.get('shut_run') != since:       # once per run of water
                    m['shut_run'] = since
                    m['shutoffs'] = m.get('shutoffs', 0) + 1
                    self.dirty = True
                    self.c.shut_water(node)
            watch.setDriver('GV7', m.get('shutoffs', 0), 56)
            recent = str(today - datetime.timedelta(days=6))
            week = [v for k, v in m.get('psi', {}).items() if k >= recent]
            if week:
                watch.setDriver('GV2', min(v[0] for v in week), 138)
                watch.setDriver('GV3', max(v[1] for v in week), 138)

    def tick(self, now=None):
        now = now or time.time()
        self.service_lines()
        for address, node in self.physical():
            self.refresh(node, now)
        for address, node in list(self.poly.getNodes().items()):
            if node.id == UV:
                self.refresh(node, now)
        self._controller(now)
        self.save()

    def _controller(self, now):
        levels = [(v, a) for a, v in self.c.batteries.items() if self.poly.getNode(a) is not None]
        level, who = min(levels) if levels else (0, None)
        self.c.setDriver('GV4', level, 51)
        self.c.setDriver('GV5', self.index(who), 25)
        silent = [(self.c.last_seen.get(a, self.c.started), a) for a, n in self.physical()]
        silent = [(t, a) for t, a in silent if now - t > self.c.stale_limit(self.poly.getNode(a)) * 3600]
        self.c.setDriver('GV6', self.index(min(silent)[1]) if silent else 0, 25)
        last = self.state.get('last_leak')
        self.c.setDriver('GV7', self.index(last[0]) if last else 0, 25)
        self.c.setDriver('GV8', self._days(last[1], now) if last else -1, 10)
        attention = sum(self.c.leaks.values())
        attention += sum(1 for v, _ in levels if v <= self.c.low_battery) + len(silent)
        for address, node in list(self.poly.getNodes().items()):
            m = self.state['nodes'].get(address, {})
            attention += sum(1 for flag in ('low', 'out', 'due', 'alarm') if m.get(flag))
        self.c.setDriver('GV9', attention, 56)
