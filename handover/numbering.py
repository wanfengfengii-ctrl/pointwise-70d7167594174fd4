from workshop_protocol import Problem, fields, label


def initialize_numbering(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS received_grants (
            edition TEXT NOT NULL,
            number INTEGER NOT NULL CHECK (number > 0),
            grant TEXT NOT NULL,
            PRIMARY KEY (edition, number)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS void_numbers (
            edition TEXT NOT NULL,
            number INTEGER NOT NULL CHECK (number > 0),
            PRIMARY KEY (edition, number)
        )
    ''')
    db.execute('''
        CREATE TABLE IF NOT EXISTS numbered_bindings (
            edition TEXT NOT NULL,
            number INTEGER NOT NULL CHECK (number > 0),
            sheet TEXT NOT NULL UNIQUE REFERENCES sheets(sheet),
            handover TEXT NOT NULL UNIQUE REFERENCES handovers(request),
            PRIMARY KEY (edition, number)
        )
    ''')


def is_void(db, edition, number):
    return db.execute('SELECT 1 FROM void_numbers WHERE edition = ? AND number = ?',
                      (edition, number)).fetchone() is not None


def grant_is_received(db, edition, number):
    return db.execute(
        'SELECT 1 FROM received_grants WHERE edition = ? AND number = ?',
        (edition, number)).fetchone() is not None


def mark_void(db, edition, numbers):
    for number in numbers:
        db.execute('INSERT OR IGNORE INTO void_numbers (edition, number) VALUES (?, ?)',
                   (edition, number))


def require_numbered_handover(db, edition, number):
    if is_void(db, edition, number):
        raise Problem('number_void', 409)
    if not grant_is_received(db, edition, number):
        raise Problem('grant_not_received', 409)
    bound = db.execute(
        'SELECT sheet, handover FROM numbered_bindings WHERE edition = ? AND number = ?',
        (edition, number)).fetchone()
    if bound is not None:
        raise Problem('number_already_bound', 409)


def bind_numbered_handover(db, edition, number, sheet, handover):
    db.execute('''
        INSERT INTO numbered_bindings (edition, number, sheet, handover)
        VALUES (?, ?, ?, ?)
    ''', (edition, number, sheet, handover))


def find_binding_for_sheet(db, sheet):
    row = db.execute(
        'SELECT edition, number FROM numbered_bindings WHERE sheet = ?', (sheet,)).fetchone()
    return None if row is None else {'edition': row['edition'], 'number': row['number']}


def find_binding_for_number(db, edition, number):
    row = db.execute(
        'SELECT sheet, handover FROM numbered_bindings WHERE edition = ? AND number = ?',
        (edition, number)).fetchone()
    return None if row is None else {'sheet': row['sheet'], 'handover': row['handover']}


def reconcile_edition(db, value):
    value = fields(value, ('edition', 'through', 'granted'))
    edition = label(value['edition'])
    through = value['through']
    granted = value['granted']
    if type(through) is not int or isinstance(through, bool) or through <= 0:
        raise Problem('invalid_close_through')
    if not isinstance(granted, list) or any(
            type(item) is not int or isinstance(item, bool) or item <= 0 for item in granted):
        raise Problem('invalid_granted_numbers')
    if db.execute('SELECT 1 FROM receipts WHERE edition = ?', (edition,)).fetchone() is None:
        raise Problem('unknown_receipt', 404)
    for item in granted:
        if item > through:
            raise Problem('invalid_granted_numbers')
    entries = []
    for number in range(1, through + 1):
        binding = find_binding_for_number(db, edition, number)
        if binding is not None:
            row = db.execute('SELECT impression FROM handovers WHERE request = ?',
                             (binding['handover'],)).fetchone()
            entries.append({'number': number, 'status': 'delivered',
                            'handover': binding['handover'], 'impression': row['impression']})
            continue
        mark_void(db, edition, [number])
        entries.append({'number': number, 'status': 'void'})
    return {'edition': edition, 'through': through, 'entries': entries}
