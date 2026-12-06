import json
from contextlib import closing
from socket import socket
from urllib.parse import quote

from demo import running
from handover.numbering import is_void
from issue.source_http import serve_source
from press.station_db import open_station
from press.station_http import serve_station
from tests import WorkshopCase, paint


def numbered_drawing():
    return {'art': '红方', 'grid': {'width': 1, 'height': 1},
            'layers': [[paint('红')]], 'allowed_offsets': [[0, 0]]}


class NumberedEditionTests(WorkshopCase):
    def prepare_numbered_edition(self, limit):
        revision = self.expect(self.source.post('/revisions', numbered_drawing()))['revision']
        self.expect(self.source.get(f'/proofs/{revision}'))
        issued = self.expect(self.source.post('/editions', {
            'revision': revision, 'offsets': [[0, 0]], 'number_limit': limit,
        }))
        bundle = self.expect(self.station.post('/receipts', {'bundle': issued['bundle']}))
        return issued['edition'], bundle['receipt']

    def grant(self, edition, number):
        return self.expect(self.source.post('/number-grants',
                                            {'edition': edition, 'number': number}))['grant']

    def print_one(self, receipt, sheet):
        self.expect(self.station.post(f'/sheets/{sheet}/trials',
                                      {'size': [1, 1], 'cells': []}))
        return self.expect(self.station.post('/impressions', {
            'request': f'I{sheet}', 'receipt': receipt, 'sheet': sheet, 'offset': [0, 0],
        }))

    def test_edition_limit_validation(self):
        revision = self.expect(self.source.post('/revisions', numbered_drawing()))['revision']
        self.expect(self.source.get(f'/proofs/{revision}'))
        body = {'revision': revision, 'offsets': [[0, 0]]}
        for bad in (0, -1, True, '3', 1.5):
            with self.subTest(bad=bad):
                self.expect(self.source.post('/editions', {**body, 'number_limit': bad}),
                            400, 'invalid_number_limit')
        issued = self.expect(self.source.post('/editions', body))
        self.assertNotIn('number_limit', issued)

    def test_grant_range_and_unknown_edition(self):
        edition, _ = self.prepare_numbered_edition(3)
        self.expect(self.source.post('/number-grants', {'edition': edition, 'number': 4}),
                    400, 'grant_number_out_of_range')
        self.expect(self.source.post('/number-grants', {'edition': edition, 'number': 0}),
                    400, 'invalid_grant_number')
        self.expect(self.source.post('/number-grants', {'edition': edition, 'number': True}),
                    400, 'invalid_grant_number')
        self.expect(self.source.post('/number-grants', {'edition': 'NOPE', 'number': 1}),
                    404, 'unknown_edition')

    def test_grant_replay_identical(self):
        edition, _ = self.prepare_numbered_edition(2)
        first = self.grant(edition, 1)
        second = self.expect(self.source.post('/number-grants',
                                              {'edition': edition, 'number': 1}))['grant']
        self.assertEqual(first, second)

    def test_grant_for_ordinary_edition_conflicts(self):
        revision = self.expect(self.source.post('/revisions', numbered_drawing()))['revision']
        self.expect(self.source.get(f'/proofs/{revision}'))
        edition = self.expect(self.source.post('/editions', {
            'revision': revision, 'offsets': [[0, 0]]}))['edition']
        self.expect(self.source.post('/number-grants', {'edition': edition, 'number': 1}),
                    409, 'edition_not_numbered')

    def test_grant_requires_received_bundle(self):
        revision = self.expect(self.source.post('/revisions', numbered_drawing()))['revision']
        self.expect(self.source.get(f'/proofs/{revision}'))
        edition = self.expect(self.source.post('/editions', {
            'revision': revision, 'offsets': [[0, 0]], 'number_limit': 2,
        }))['edition']
        grant = self.grant(edition, 1)
        self.expect(self.station.post('/receipts', {'grant': grant}),
                    404, 'unknown_receipt')

    def test_grant_intake_and_replay(self):
        edition, _ = self.prepare_numbered_edition(2)
        grant = self.grant(edition, 1)
        accepted = self.expect(self.station.post('/receipts', {'grant': grant}))
        self.assertEqual(accepted, {'edition': edition, 'number': 1})
        replay = self.expect(self.station.post('/receipts', {'grant': grant}))
        self.assertEqual(replay, accepted)

    def test_bad_grant_fingerprint_rejected(self):
        edition, _ = self.prepare_numbered_edition(2)
        grant = self.grant(edition, 1)
        tampered = json.loads(json.dumps(grant))
        tampered['number'] = 2
        self.expect(self.station.post('/receipts', {'grant': tampered}),
                    400, 'bad_grant_fingerprint')

    def test_numbered_handover_binding_rules(self):
        edition, receipt = self.prepare_numbered_edition(3)
        grant_one = self.grant(edition, 1)
        self.expect(self.station.post('/receipts', {'grant': grant_one}))
        self.print_one(receipt, 'P')
        self.expect(self.station.post('/handover', {'request': 'HP', 'sheet': 'P'}),
                    409, 'number_required')
        delivery = self.expect(self.station.post('/handover', {
            'request': 'HP', 'sheet': 'P', 'number': 1,
        }))
        self.assertEqual(delivery['number'], 1)
        self.assertEqual(delivery['impression'], 'IP')
        # Replay with identical parameters.
        self.assertEqual(self.expect(self.station.post('/handover', {
            'request': 'HP', 'sheet': 'P', 'number': 1,
        })), delivery)
        # Changed parameters on the same request conflict.
        self.expect(self.station.post('/handover', {
            'request': 'HP', 'sheet': 'P', 'number': 2}), 409, 'handover_request_conflict')
        # Number already bound.
        self.print_one(receipt, 'Q')
        self.expect(self.station.post('/handover', {
            'request': 'HQ', 'sheet': 'Q', 'number': 1}), 409, 'number_already_bound')
        # Sheet already bound cannot take another number.
        grant_two = self.grant(edition, 2)
        self.expect(self.station.post('/receipts', {'grant': grant_two}))
        self.expect(self.station.post('/handover', {
            'request': 'HX', 'sheet': 'P', 'number': 2}), 409, 'sheet_already_bound')

    def test_handover_without_grant_rejected(self):
        edition, receipt = self.prepare_numbered_edition(3)
        self.print_one(receipt, 'P')
        self.expect(self.station.post('/handover', {
            'request': 'HP', 'sheet': 'P', 'number': 1}), 409, 'grant_not_received')

    def test_invalid_handover_number(self):
        edition, receipt = self.prepare_numbered_edition(2)
        grant = self.grant(edition, 1)
        self.expect(self.station.post('/receipts', {'grant': grant}))
        self.print_one(receipt, 'P')
        self.expect(self.station.post('/handover', {
            'request': 'HP', 'sheet': 'P', 'number': 0}), 400, 'invalid_handover_number')
        self.expect(self.station.post('/handover', {
            'request': 'HQ', 'sheet': 'P', 'number': True}), 400, 'invalid_handover_number')

    def test_close_validation_and_unknown_lookup(self):
        edition, _ = self.prepare_numbered_edition(2)
        self.expect(self.source.post('/edition-closes', {
            'request': 'C1', 'edition': edition, 'through': 3}),
            400, 'close_through_out_of_range')
        self.expect(self.source.post('/edition-closes', {
            'request': 'C1', 'edition': edition, 'through': 0}),
            400, 'invalid_close_through')
        self.expect(self.source.get('/edition-closes/GONE'), 404, 'unknown_close')

    def test_close_one_per_edition_and_param_conflict(self):
        edition, _ = self.prepare_numbered_edition(4)
        first = {'request': 'C1', 'edition': edition, 'through': 2}
        self.expect(self.source.post('/edition-closes', first))
        self.expect(self.source.post('/edition-closes', {**first, 'through': 1}),
                    409, 'close_request_conflict')
        self.expect(self.source.post('/edition-closes', {**first, 'request': 'C2'}),
                    409, 'edition_close_exists')

    def test_full_unissued_close_without_station(self):
        edition, _ = self.prepare_numbered_edition(2)
        with closing(socket()) as reserved:
            reserved.bind(('127.0.0.1', 0))
            dead_port = reserved.getsockname()[1]
        previous = self.source
        import os
        old = os.environ.get('WORKSHOP_STATION_URL')
        os.environ['WORKSHOP_STATION_URL'] = f'http://127.0.0.1:{dead_port}'
        try:
            formal = self.expect(self.source.post('/edition-closes', {
                'request': 'C1', 'edition': edition, 'through': 2}))
        finally:
            if old is None:
                os.environ.pop('WORKSHOP_STATION_URL', None)
            else:
                os.environ['WORKSHOP_STATION_URL'] = old
        self.assertEqual(formal['status'], 'closed')
        self.assertEqual(formal['entries'], [
            {'number': 1, 'status': 'void'}, {'number': 2, 'status': 'void'}])
        # Closed prefix numbers can never be granted for the first time.
        self.expect(self.source.post('/number-grants', {'edition': edition, 'number': 1}),
                    409, 'number_prefix_closed')

    def test_offline_close_then_reconcile_and_void_enforcement(self):
        edition, receipt = self.prepare_numbered_edition(4)
        grant_one = self.grant(edition, 1)
        self.grant(edition, 2)
        self.expect(self.station.post('/receipts', {'grant': grant_one}))
        self.print_one(receipt, 'P')
        self.expect(self.station.post('/handover', {
            'request': 'HP', 'sheet': 'P', 'number': 1}))
        self.stop_source()
        with closing(socket()) as reserved:
            reserved.bind(('127.0.0.1', 0))
            dead_port = reserved.getsockname()[1]
        import os
        old = os.environ.get('WORKSHOP_STATION_URL')
        os.environ['WORKSHOP_STATION_URL'] = f'http://127.0.0.1:{dead_port}'
        try:
            self.reopen_source()
            pending = self.expect(self.source.post('/edition-closes', {
                'request': 'C1', 'edition': edition, 'through': 3}), status=202)
            self.assertEqual(pending['status'], 'pending')
            self.assertNotIn('entries', pending)
            # Lookup is read-only and stays pending.
            again = self.expect(self.source.get('/edition-closes/C1'), status=202)
            self.assertEqual(again, pending)
        finally:
            if old is None:
                os.environ.pop('WORKSHOP_STATION_URL', None)
            else:
                os.environ['WORKSHOP_STATION_URL'] = old
        # Prefix first grants are blocked even while pending; suffix grants still work.
        self.expect(self.source.post('/number-grants', {'edition': edition, 'number': 3}),
                    409, 'number_prefix_closed')
        grant_four = self.expect(self.source.post('/number-grants', {
            'edition': edition, 'number': 4}))['grant']
        self.reopen_source()
        # Point the source back at the live companion station.
        os.environ['WORKSHOP_STATION_URL'] = f'http://127.0.0.1:{self.station.port}'
        formal = self.expect(self.source.post('/edition-closes', {
            'request': 'C1', 'edition': edition, 'through': 3}))
        self.assertEqual(formal['entries'], [
            {'number': 1, 'status': 'delivered', 'handover': 'HP', 'impression': 'IP'},
            {'number': 2, 'status': 'void'},
            {'number': 3, 'status': 'void'},
        ])
        # Formal list is replayable by the original request.
        self.assertEqual(self.expect(self.source.get('/edition-closes/C1')), formal)
        self.reopen_station()
        # Void numbers reject late grants and first handovers.
        late_grant = self.grant(edition, 2)
        self.expect(self.station.post('/receipts', {'grant': late_grant}),
                    409, 'number_void')
        self.print_one(receipt, 'Q')
        self.expect(self.station.post('/handover', {
            'request': 'HQ', 'sheet': 'Q', 'number': 2}), 409, 'number_void')
        # Suffix work still proceeds.
        self.expect(self.station.post('/receipts', {'grant': grant_four}))
        self.print_one(receipt, 'R')
        suffix = self.expect(self.station.post('/handover', {
            'request': 'HR', 'sheet': 'R', 'number': 4}))
        self.assertEqual(suffix['number'], 4)
        with closing(open_station(self.station_db)) as db:
            self.assertTrue(is_void(db, edition, 2))
            self.assertTrue(is_void(db, edition, 3))

    def test_invalid_fields_400(self):
        edition, _ = self.prepare_numbered_edition(1)
        self.expect(self.source.post('/number-grants', {'edition': edition}),
                    400, 'invalid_fields')
        self.expect(self.source.post('/number-grants', {
            'edition': edition, 'number': 1, 'extra': 1}), 400, 'invalid_fields')
        self.expect(self.station.post('/receipts', {}), 400, 'invalid_fields')

    def test_unknown_routes_404(self):
        self.expect(self.source.post('/nope', {}), 404, 'unknown_route')
        self.expect(self.station.post('/nope', {}), 404, 'unknown_route')
        self.expect(self.source.get('/edition-closes'), 404, 'unknown_route')

    def test_sheet_cannot_bind_two_numbers(self):
        edition, receipt = self.prepare_numbered_edition(3)
        for number in (1, 2):
            self.expect(self.station.post('/receipts',
                                          {'grant': self.grant(edition, number)}))
        self.print_one(receipt, 'P')
        self.expect(self.station.post('/handover', {
            'request': 'HP', 'sheet': 'P', 'number': 1}))
        # Same physical sheet cannot be first-bound to another number.
        self.expect(self.station.post('/handover', {
            'request': 'HQ', 'sheet': 'P', 'number': 2}), 409, 'sheet_already_bound')

    def test_ordinary_edition_keeps_plain_handover(self):
        revision = self.expect(self.source.post('/revisions', numbered_drawing()))['revision']
        self.expect(self.source.get(f'/proofs/{revision}'))
        issued = self.expect(self.source.post('/editions', {
            'revision': revision, 'offsets': [[0, 0]]}))
        receipt = self.expect(self.station.post('/receipts',
                                                {'bundle': issued['bundle']}))['receipt']
        self.print_one(receipt, 'S')
        plain = self.expect(self.station.post('/handover',
                                              {'request': 'HS', 'sheet': 'S'}))
        self.assertNotIn('number', plain)
        # Ordinary paper rejects a numbered handover outright.
        self.expect(self.station.post('/handover', {
            'request': 'HN', 'sheet': 'S', 'number': 1}), 409, 'grant_not_received')

    def test_unknown_sheet_handover_404(self):
        edition, receipt = self.prepare_numbered_edition(2)
        self.expect(self.station.post('/receipts',
                                      {'grant': self.grant(edition, 1)}))
        self.expect(self.station.post('/handover', {
            'request': 'HX', 'sheet': 'GHOST', 'number': 1}), 404, 'unknown_sheet')

    def test_close_unknown_edition_404(self):
        self.expect(self.source.post('/edition-closes', {
            'request': 'C9', 'edition': 'E999', 'through': 1}), 404, 'unknown_edition')

    def test_grant_outside_prefix_still_issued_after_close(self):
        edition, _ = self.prepare_numbered_edition(5)
        self.expect(self.source.post('/edition-closes', {
            'request': 'C1', 'edition': edition, 'through': 2}))
        # Prefix blocked.
        self.expect(self.source.post('/number-grants',
                                     {'edition': edition, 'number': 1}),
                    409, 'number_prefix_closed')
        # Outside the segment still works.
        outside = self.expect(self.source.post('/number-grants',
                                               {'edition': edition, 'number': 3}))
        self.assertEqual(outside['grant']['number'], 3)

    def test_malformed_grant_payloads_400(self):
        for bad in ({}, {'grant': {'version': 1}}, {'grant': {'version': 2}},
                    {'grant': 'nope'}):
            with self.subTest(bad=bad):
                status, body = self.station.post('/receipts', bad)
                self.assertEqual(status, 400, body)

    def test_close_request_fields_validated(self):
        edition, _ = self.prepare_numbered_edition(2)
        self.expect(self.source.post('/edition-closes', {
            'request': 'C1', 'edition': edition}), 400, 'invalid_fields')
        self.expect(self.source.post('/edition-closes', {
            'request': 'C1', 'edition': edition, 'through': 1, 'extra': 1}),
            400, 'invalid_fields')

