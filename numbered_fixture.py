import argparse
import json
import os
import signal
from contextlib import ExitStack, closing, contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socket import socket
from tempfile import TemporaryDirectory

from check_project import main as original_regression
from demo import check_equal, running, success
from issue.source_http import serve_source
from press.station_http import serve_station


@contextmanager
def source_at(db, station_port):
    previous = os.environ.get('WORKSHOP_STATION_URL')
    os.environ['WORKSHOP_STATION_URL'] = f'http://127.0.0.1:{station_port}'
    try:
        with running(serve_source, db) as source:
            yield source
    finally:
        if previous is None:
            os.environ.pop('WORKSHOP_STATION_URL', None)
        else:
            os.environ['WORKSHOP_STATION_URL'] = previous


@contextmanager
def unavailable_station():
    with socket() as reserved:
        reserved.bind(('127.0.0.1', 0))
        yield reserved.getsockname()[1]


def edition(source, station, limit=None):
    drawing = {'art': '红方', 'grid': {'width': 1, 'height': 1},
               'layers': [[{'x': 0, 'y': 0, 'action': 'paint', 'color': '红'}]],
               'allowed_offsets': [[0, 0]]}
    revision = success(source.post('/revisions', drawing))['revision']
    success(source.get(f'/proofs/{revision}'))
    request = {'revision': revision, 'offsets': [[0, 0]]}
    if limit is not None:
        request['number_limit'] = limit
    issued = success(source.post('/editions', request))
    receipt = None
    if station is not None:
        receipt = success(station.post('/receipts', {'bundle': issued['bundle']}))['receipt']
    return issued['edition'], receipt


def print_sheet(station, receipt, sheet):
    success(station.post(f'/sheets/{sheet}/trials', {'size': [1, 1], 'cells': []}))
    result = success(station.post('/impressions', {
        'request': f'I{sheet}', 'sheet': sheet, 'receipt': receipt, 'offset': [0, 0],
    }))
    check_equal(result['surface'], [['红']], 'physical impression')
    return result


def discard_success(client, route, body):
    with closing(HTTPConnection('127.0.0.1', client.port, timeout=5)) as conn:
        conn.request('POST', route, json.dumps(body), {'Content-Type': 'application/json'})
        with conn.getresponse() as response:
            check_equal(response.status, 200, f'{route} committed before losing response body')


def rejected(response, expected, label):
    status, body = response
    check_equal(status, expected, label)
    if not isinstance(body.get('error'), str):
        raise AssertionError(f'{label}: missing error code')


def assert_pending(response, label):
    status, value = response
    check_equal((status, value.get('status'), 'entries' in value), (202, 'pending', False), label)


def probe(directory):
    with running(serve_station, directory / 'station.sqlite3') as station:
        with source_at(directory / 'source.sqlite3', station.port) as source:
            edition_id, receipt = edition(source, station)
        impression = print_sheet(station, receipt, 'P')
        request = {'request': 'HP', 'sheet': 'P'}
        discard_success(station, '/handover', request)
    with running(serve_station, directory / 'station.sqlite3') as station:
        recovered = success(station.post('/handover', request))
    expected = {**impression, 'request': 'HP', 'impression': 'IP'}
    check_equal(recovered, expected, 'ordinary handover restored after restart')
    return {'edition': edition_id, 'discarded_response_for': request, 'recovered': recovered}


def exercise(directory):
    source_db = directory / 'source.sqlite3'
    station_db = directory / 'station.sqlite3'
    requests = {1: {'request': 'HP', 'sheet': 'P', 'number': 1},
                2: {'request': 'HQ', 'sheet': 'Q', 'number': 2},
                3: {'request': 'HU', 'sheet': 'U', 'number': 3},
                5: {'request': 'HR', 'sheet': 'R', 'number': 5}}
    with running(serve_station, station_db) as station:
        with source_at(source_db, station.port) as source:
            edition_id, bundle_receipt = edition(source, station, 6)
            grants = {}
            for number in requests:
                body = {'edition': edition_id, 'number': number}
                grants[number] = success(source.post('/number-grants', body))['grant']
                check_equal(success(source.post('/number-grants', body))['grant'], grants[number], 'grant replay')
        for number in (1, 3, 5):
            value = success(station.post('/receipts', {'grant': grants[number]}))
            check_equal((value['edition'], value['number']), (edition_id, number), 'received grant identity')
        for body in requests.values():
            print_sheet(station, bundle_receipt, body['sheet'])
        rejected(station.post('/handover', {'request': 'HP', 'sheet': 'P'}), 409, 'number required')
        discard_success(station, '/handover', requests[1])

    close = {'request': 'CLOSE-A', 'edition': edition_id, 'through': 4}
    close_path = '/edition-closes/CLOSE-A'
    with unavailable_station() as port, source_at(source_db, port) as source:
        assert_pending(source.post('/edition-closes', close), 'offline application accepted')
        assert_pending(source.get(close_path), 'no formal list while the station is unreachable')
        rejected(source.post('/number-grants', {'edition': edition_id, 'number': 4}), 409, 'new prefix grant blocked')
        success(source.post('/number-grants', {'edition': edition_id, 'number': 6}))
        rejected(source.post('/edition-closes', {**close, 'through': 2}), 409, 'request parameters preserved')
        rejected(source.post('/edition-closes', {**close, 'request': 'CLOSE-B'}), 409, 'one close per edition')

    with running(serve_station, station_db) as station:
        rejected(station.post('/handover', {**requests[5], 'sheet': 'P'}), 409, 'paper already bound')
        suffix = success(station.post('/handover', requests[5]))
        check_equal((suffix['number'], suffix['impression']), (5, 'IR'), 'suffix deliverable offline')
        with source_at(source_db, station.port) as source:
            assert_pending(source.get(close_path), 'lookup does not advance a reachable pending close')
            discard_success(source, '/edition-closes', close)
            formal = success(source.get(close_path))
        original = success(station.post('/handover', requests[1]))
        check_equal((original['number'], original['impression']), (1, 'IP'), 'lost handover recovered')
        check_equal(formal['status'], 'closed', 'formal list')
        check_equal(formal['entries'], [
            {'number': 1, 'status': 'delivered', 'handover': 'HP', 'impression': 'IP'},
            {'number': 2, 'status': 'void'}, {'number': 3, 'status': 'void'},
            {'number': 4, 'status': 'void'},
        ], 'number-by-number final result')
        rejected(station.post('/receipts', {'grant': grants[2]}), 409, 'late grant void')
        rejected(station.post('/handover', requests[2]), 409, 'late handover void')
        rejected(station.post('/handover', requests[3]), 409, 'received but unused grant void')
        rejected(station.post('/handover', {**requests[1], 'sheet': 'Q', 'request': 'OTHER'}), 409, 'number already bound')
        rejected(station.post('/handover', {**requests[1], 'number': 5}), 409, 'handover parameters preserved')

    with running(serve_station, station_db) as station, source_at(source_db, station.port) as source:
        check_equal(success(source.post('/edition-closes', close)), formal, 'formal list replay on reopen')
        check_equal(success(station.post('/handover', requests[1])), original, 'prefix handover replay on reopen')
        check_equal(success(station.post('/handover', requests[5])), suffix, 'suffix handover replay on reopen')
        rejected(station.post('/receipts', {'grant': grants[2]}), 409, 'void persists on reopen')

    with unavailable_station() as port, source_at(source_db, port) as source:
        empty_id, _ = edition(source, None, 2)
        empty = {'request': 'CLOSE-UNISSUED', 'edition': empty_id, 'through': 1}
        empty_formal = success(source.post('/edition-closes', empty))
        check_equal((empty_formal['status'], empty_formal['entries']),
                    ('closed', [{'number': 1, 'status': 'void'}]), 'unissued prefix closes without station')
        rejected(source.post('/number-grants', {'edition': empty_id, 'number': 1}), 409, 'unissued void cannot be granted')
        success(source.post('/number-grants', {'edition': empty_id, 'number': 2}))
        rejected(source.post('/number-grants', {'edition': empty_id, 'number': True}), 400, 'integer number required')
        rejected(source.get('/edition-closes/UNKNOWN'), 404, 'unknown close request')
    return {'formal': formal, 'recovered_handover': original, 'offline_suffix': suffix,
            'unissued_only': empty_formal}


def serve(directory, host, port):
    with running(serve_station, directory / 'station.sqlite3') as station:
        with source_at(directory / 'source.sqlite3', station.port) as source:
            class Preview(BaseHTTPRequestHandler):
                def relay(self):
                    if self.command == 'GET' and self.path == '/_ready':
                        data, status = b'{"ready":true}', 200
                    else:
                        target = source
                        route = self.path
                        if route.startswith('/station/'):
                            target, route = station, route[len('/station'):]
                        size = int(self.headers.get('Content-Length', '0'))
                        body = self.rfile.read(size) if size else None
                        with closing(HTTPConnection('127.0.0.1', target.port, timeout=8)) as conn:
                            conn.request(self.command, route, body, {'Content-Type': 'application/json'})
                            with conn.getresponse() as response:
                                data, status = response.read(), response.status
                    self.send_response(status)
                    self.send_header('Content-Type', 'application/json; charset=utf-8')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

                do_GET = do_POST = relay

            with ThreadingHTTPServer((host, port), Preview) as preview:
                preview.serve_forever()


def stop(_signum, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser()
    actions = parser.add_subparsers(dest='mode', required=True)
    actions.add_parser('probe')
    actions.add_parser('exercise')
    actions.add_parser('verify')
    preview = actions.add_parser('serve')
    preview.add_argument('--host', default='127.0.0.1')
    preview.add_argument('--port', required=True, type=int)
    preview.add_argument('--directory', type=Path)
    args = parser.parse_args()
    if args.mode == 'verify':
        code = original_regression()
        if code:
            raise SystemExit(code)
        with TemporaryDirectory(prefix='numbered-verify-exercise-') as verify_directory:
            exercise(Path(verify_directory))
        with TemporaryDirectory(prefix='numbered-verify-probe-') as verify_directory:
            probe(Path(verify_directory))
        print('NUMBERED VERIFY PASS')
        return
    with ExitStack() as stack:
        directory = getattr(args, 'directory', None)
        if directory is None:
            directory = Path(stack.enter_context(TemporaryDirectory(prefix='numbered-editions-')))
        if args.mode == 'serve':
            signal.signal(signal.SIGTERM, stop)
            try:
                serve(directory, args.host, args.port)
            except KeyboardInterrupt:
                return
        else:
            result = (probe if args.mode == 'probe' else exercise)(directory)
            print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
