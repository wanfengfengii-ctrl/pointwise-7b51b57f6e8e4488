import argparse
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, is_dataclass
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from inspect import signature
import json
from pathlib import Path
import sqlite3
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from handover.archive import ReleaseArchive, get_release
from handover.release import FinishResult, sign_release
from production.packages import PackageBook, issue_package
from record.freeze import read_frozen_take, setup_frozen_takes
from record.intake import read_record, submit_record
from record.takes import TakeBook
from relay.ledger import RelayRequestBook
from relay.protocol import RelayConflict, RelayPending
from relay.source_flow import POLICY_DISPATCH, handle_source_relay, relay_policy, source_progress
from relay.source_store import SourceRelayBook
from session.configurations import ConfigurationBook, ConfigurationConflict
from session.opening import setup_recordings, start_recording
from session.soundcheck import submit_soundcheck


def connect_database(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=5)
    db.execute('PRAGMA foreign_keys = ON')
    return db


_current_handler: ContextVar['JsonHandler'] = ContextVar('current_handler')


class JsonHandler(BaseHTTPRequestHandler):
    post_routes = {}
    get_routes = {}

    def __init__(self, *args, db_path: str | Path, **kwargs):
        self.db_path = db_path
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        pass

    def _send(self, status_code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_response(status_code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> dict:
        length = self.headers.get('Content-Length', '')
        if not length.isascii() or not length.isdecimal():
            raise ValueError('a JSON body with Content-Length is required')
        payload = json.loads(self.rfile.read(int(length)).decode('utf-8'))
        if not isinstance(payload, dict):
            raise ValueError('request body must be a JSON object')
        return payload

    @staticmethod
    def _query(query: str) -> dict:
        values = parse_qs(query, keep_blank_values=True, strict_parsing=True)
        if any(len(value) != 1 for value in values.values()):
            raise ValueError('each query argument must appear once')
        return {key: value[0] for key, value in values.items()}

    def _dispatch(self, routes: dict, post: bool) -> None:
        target = urlsplit(self.path)
        endpoint = routes.get(target.path)
        if endpoint is None:
            self._send(404, {'status': 'not_found', 'error': 'unknown route'})
            return
        token = _current_handler.set(self)
        try:
            arguments = self._body() if post else self._query(target.query)
            try:
                signature(endpoint).bind(None, **arguments)
            except TypeError as error:
                raise ValueError(str(error)) from error
            with closing(connect_database(self.db_path)) as db:
                result = endpoint(db, **arguments)
            payload = asdict(result) if is_dataclass(result) else result
            payload = {key: value for key, value in payload.items() if value is not None}
            self._send(409 if payload.get('status') == 'conflict' else 200, payload)
        except RelayPending as pending:
            self._send(202, pending.payload)
        except RelayConflict as error:
            self._send(409, {'status': 'conflict', 'error': str(error)})
        except ConfigurationConflict as error:
            self._send(409, {'status': 'conflict', 'error': str(error)})
        except ValueError as error:
            self._send(400, {'status': 'invalid', 'error': str(error)})
        except KeyError as error:
            self._send(404, {'status': 'not_found', 'error': error.args[0]})
        finally:
            _current_handler.reset(token)

    def do_POST(self) -> None:
        self._dispatch(self.post_routes, True)

    def do_GET(self) -> None:
        self._dispatch(self.get_routes, False)


def _start(db, *, configuration_id, recording_key, first_beat=1, mic_relay=False):
    binding = start_recording(db, configuration_id=configuration_id,
                              recording_key=recording_key, first_beat=first_beat, mic_relay=mic_relay)
    return {'status': 'ok', **asdict(binding)} if binding else {'status': 'not_ready'}


def _read_record(db, *, recording_id, beat, microphone_id):
    return read_record(db, recording_id=recording_id, beat=int(beat), microphone_id=microphone_id)


def _read_frozen(db, *, segment_id):
    return {'status': 'ok', 'take': asdict(read_frozen_take(db, segment_id))}


def _read_release(db, *, release_id):
    return FinishResult('ok', get_release(db, release_id=release_id))


def _health(_db):
    return {'status': 'ok'}


def _mic_relay_policy(db):
    return relay_policy(_current_handler.get().relay_policy)


def _mic_relay(db, **arguments):
    return handle_source_relay(db, _current_handler.get().relay_policy, **arguments)


def _mic_relay_progress(db, *, relay_id):
    return source_progress(db, relay_id=relay_id)


class SourceHandler(JsonHandler):
    relay_policy = POLICY_DISPATCH
    post_routes = {
        '/soundcheck': submit_soundcheck, '/start': _start, '/record': submit_record,
        '/issue': issue_package, '/finish': sign_release, '/mic-relay': _mic_relay,
    }
    get_routes = {
        '/record': _read_record, '/take': _read_frozen, '/finish': _read_release,
        '/health': _health, '/mic-relay': _mic_relay_progress,
        '/mic-relay/policy': _mic_relay_policy,
    }


def build_source_server(db_path: str | Path, port: int = 0,
                        relay_policy_name: str = POLICY_DISPATCH) -> ThreadingHTTPServer:
    if relay_policy_name not in ('dispatch', 'prepared'):
        raise ValueError('relay policy must be dispatch or prepared')
    with closing(connect_database(db_path)) as db, db:
        ConfigurationBook(db).setup()
        setup_recordings(db)
        TakeBook(db).setup()
        setup_frozen_takes(db)
        PackageBook(db).setup()
        ReleaseArchive(db).setup()
        SourceRelayBook(db).setup()
        RelayRequestBook(db).setup()

    class _ConfiguredSourceHandler(SourceHandler):
        relay_policy = relay_policy_name

    return ThreadingHTTPServer(('127.0.0.1', port),
                               partial(_ConfiguredSourceHandler, db_path=db_path))


def server_url(server: ThreadingHTTPServer) -> str:
    return f'http://127.0.0.1:{server.server_port}'


@contextmanager
def running_server(server: ThreadingHTTPServer):
    with server:
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
        worker.start()
        try:
            yield server_url(server)
        finally:
            server.shutdown()
            worker.join()


def request_json(base_url: str, path: str, *, body: dict | None = None,
                 query: dict | None = None) -> tuple[int, dict]:
    url = base_url + path
    if query is not None:
        url += '?' + urlencode(query)
    data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
    request = Request(url, data=data, headers={'Content-Type': 'application/json'} if data is not None else {})
    try:
        reply = urlopen(request, timeout=5)
    except HTTPError as error:
        reply = error
    with reply:
        return reply.code, json.load(reply)


def run_main(builder, description: str) -> None:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--db', required=True, type=Path)
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    with builder(args.db, args.port) as server:
        print(server_url(server), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


def main() -> None:
    parser = argparse.ArgumentParser(description='柳桥社区电台录音制作端')
    parser.add_argument('--db', required=True, type=Path)
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--relay-policy', choices=('dispatch', 'prepared'), default=POLICY_DISPATCH)
    args = parser.parse_args()
    with build_source_server(args.db, args.port, args.relay_policy) as server:
        print(server_url(server), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()
