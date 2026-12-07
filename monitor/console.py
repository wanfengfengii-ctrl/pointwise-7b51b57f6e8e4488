from contextlib import closing
from functools import partial
from http.server import ThreadingHTTPServer
from pathlib import Path

from monitor.intake import receive_package
from monitor.playback import listen_window
from monitor.receipts import ReceiptStore
from production.console import JsonHandler, connect_database, run_main
from relay.ledger import RelayRequestBook
from relay.monitor_flow import handle_monitor_relay, monitor_progress
from relay.monitor_store import MonitorRelayBook


def _mic_relay(db, **arguments):
    return handle_monitor_relay(db, **arguments)


def _mic_relay_progress(db, *, relay_id):
    return monitor_progress(db, relay_id=relay_id)


class MonitorHandler(JsonHandler):
    post_routes = {
        '/receive': receive_package, '/listen': listen_window, '/mic-relay': _mic_relay,
    }
    get_routes = {'/mic-relay': _mic_relay_progress}


def build_monitor_server(db_path: str | Path, port: int = 0) -> ThreadingHTTPServer:
    with closing(connect_database(db_path)) as db, db:
        ReceiptStore(db).setup()
        MonitorRelayBook(db).setup()
        RelayRequestBook(db).setup()
    return ThreadingHTTPServer(('127.0.0.1', port), partial(MonitorHandler, db_path=db_path))


def main() -> None:
    run_main(build_monitor_server, '柳桥社区电台独立返听端')


if __name__ == '__main__':
    main()
