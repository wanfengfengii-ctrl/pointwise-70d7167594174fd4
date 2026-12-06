import json

from issue.bundle import bundle_fingerprint
from workshop_protocol import Problem, fields, json_text, label


def initialize_grants(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS number_grants (
            edition TEXT NOT NULL,
            number INTEGER NOT NULL CHECK (number > 0),
            grant TEXT NOT NULL,
            PRIMARY KEY (edition, number)
        )
    ''')


def encode_grant(edition, number):
    envelope = {'version': 1, 'edition': edition, 'number': number}
    return {**envelope, 'fingerprint': bundle_fingerprint(envelope)}


def decode_grant(value):
    envelope = fields(value, ('version', 'edition', 'number', 'fingerprint'))
    if type(envelope['version']) is not int or envelope['version'] != 1:
        raise Problem('unknown_grant_version')
    edition = label(envelope['edition'], 'invalid_grant_edition')
    number = envelope['number']
    if type(number) is not int or isinstance(number, bool) or number <= 0:
        raise Problem('invalid_grant_number')
    unsigned = {'version': envelope['version'], 'edition': edition, 'number': number}
    if not isinstance(envelope['fingerprint'], str) or envelope['fingerprint'] != bundle_fingerprint(unsigned):
        raise Problem('bad_grant_fingerprint')
    return edition, number


def get_edition_limit(db, edition):
    row = db.execute('SELECT number_limit FROM editions WHERE edition = ?', (edition,)).fetchone()
    if row is None:
        raise Problem('unknown_edition', 404)
    return row['number_limit']


def issue_grant(db, value):
    value = fields(value, ('edition', 'number'))
    edition = label(value['edition'])
    number = value['number']
    if type(number) is not int or isinstance(number, bool) or number <= 0:
        raise Problem('invalid_grant_number')
    limit = get_edition_limit(db, edition)
    if limit is None:
        raise Problem('edition_not_numbered', 409)
    if number > limit:
        raise Problem('grant_number_out_of_range', 400)
    row = db.execute('SELECT grant FROM number_grants WHERE edition = ? AND number = ?',
                     (edition, number)).fetchone()
    if row is not None:
        return {'grant': json.loads(row['grant'])}
    close = db.execute(
        'SELECT through FROM edition_closes WHERE edition = ?', (edition,)).fetchone()
    if close is not None and number <= close['through']:
        raise Problem('number_prefix_closed', 409)
    grant = encode_grant(edition, number)
    db.execute('INSERT INTO number_grants (edition, number, grant) VALUES (?, ?, ?)',
               (edition, number, json_text(grant)))
    return {'grant': grant}


def list_granted_numbers(db, edition, through):
    rows = db.execute(
        'SELECT number FROM number_grants WHERE edition = ? AND number <= ? ORDER BY number',
        (edition, through)).fetchall()
    return [row['number'] for row in rows]
