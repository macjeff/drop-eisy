"""Which node values send a phone or Alexa alert."""
TITLE = 'Drop'
QUIET = ('water use', 'away water', 'service', 'bulb change', 'cartridge')   # no "OK again"
# (nodedef, driver, label, bad values or 'count' or 'new', words, good values)
RULES = [
    ('DROPHUB', 'ST', 'leak', {1}, {1: 'detected', 0: 'cleared'}, (0,)),
    ('DROPPV', 'ST', 'leak', {1}, {1: 'detected', 0: 'cleared'}, (0,)),
    ('DROPPC', 'ST', 'leak', {1}, {1: 'detected', 0: 'cleared'}, (0,)),
    ('DROPLEAK', 'ST', 'leak', {1}, {1: 'detected', 0: 'cleared'}, (0,)),
    ('DROPRO', 'ST', 'leak', {1}, {1: 'detected', 0: 'cleared'}, (0,)),
    ('DROPALRT', 'ST', 'sensor input', {1}, {1: 'abnormal', 0: 'normal'}, (0,)),
    ('DROPALRT', 'GV2', 'power', {1}, {1: 'lost', 0: 'restored'}, (0,)),
    ('DROPSALT', 'ST', 'salt', {1}, {1: 'low', 0: 'normal'}, (0,)),
    ('DROPWTCH', 'ST', 'running water', {1}, {1: 'too long', 0: 'stopped'}, (0,)),
    ('DROPWTCH', 'GV1', 'pressure', {1}, {1: 'low', 0: 'normal'}, (0,)),
    ('DROPWTCH', 'GV4', 'slow leak', {1}, {1: 'possible', 0: 'cleared'}, (0,)),
    ('DROPWTCH', 'GV5', 'water use', {1}, {1: 'high today', 0: 'normal'}, (0,)),
    ('DROPWTCH', 'GV6', 'away water', {1}, {1: 'used', 0: 'none'}, (0,)),
    ('DROPPC', 'GV5', 'pump', {1}, {1: 'short cycling', 0: 'normal'}, (0,)),
    ('DROPLEAK', 'GV1', 'freeze', {1}, {1: 'warning', 0: 'cleared'}, (0,)),
    ('DROPSOFT', 'GV11', 'service', {1}, {1: 'due', 0: 'done'}, (0,)),
    ('DROPFILT', 'GV11', 'service', {1}, {1: 'due', 0: 'done'}, (0,)),
    ('DROPRO', 'GV11', 'service', {1}, {1: 'due', 0: 'done'}, (0,)),
    ('DROPUV', 'GV4', 'bulb change', {1}, {1: 'due', 0: 'done'}, (0,)),
    ('DROPRO', 'GV6', 'cartridge', {1}, {1: 'needs replacing', 0: 'replaced'}, (0,)),
    ('DROPCTRL', 'GV2', 'low batteries', 'count', {}, ()),
    ('DROPCTRL', 'GV3', 'devices not reporting', 'count', {}, ()),
]
