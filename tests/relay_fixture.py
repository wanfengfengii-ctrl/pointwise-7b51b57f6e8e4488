import json
from contextlib import closing
from http.client import HTTPConnection
from urllib.parse import urlsplit
import unittest

from tests.support import RadioCase


def record_example(case, binding, *, second_interruption=0):
    case.populate(binding, [8, 8], [6, second_interruption], [0, 0])


def discard_reply(service, path, body):
    address = urlsplit(service.url)
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    with closing(HTTPConnection(address.hostname, address.port, timeout=5)) as connection:
        connection.request("POST", path, body=data, headers={"Content-Type": "application/json"})
        with closing(connection.getresponse()):
            pass


class RelayBaselineExample(RadioCase):
    use_process = True

    def test_ordinary_middle_beat_offline(self):
        binding = self.start("mic-relay-example")
        record_example(self, binding)
        issue = {"recording_id": binding["recording_id"], "start_beat": 2, "end_beat": 2, "kind": "monitor"}
        discard_reply(self.source, "/issue", issue)
        self.source.reopen()
        segment_id = f"{binding['take_id']}:2-2"
        frozen = self.invoke(self.source, "/take", query={"segment_id": segment_id})
        self.assertEqual(frozen["take"]["segment_id"], segment_id)
        package = self.invoke(self.source, "/issue", body=issue)["package"]
        receipt = self.receive(package)
        program = self.issue(binding, 1, 2, "program")["package"]
        release = self.finish(program)["release"]
        self.assertEqual(release["program"]["samples"], [10, 4])
        self.source.close()
        self.monitor.reopen()
        self.assertEqual(self.receive(package), receipt)
        results = {listener: self.listen(binding, listener, 2, 2) for listener in ("A", "B")}
        waiting = self.listen(binding, "A", 1, 2)
        self.assertEqual(waiting, {"status": "waiting"})
        self.assertEqual({listener: value["samples"] for listener, value in results.items()}, {"A": [8], "B": [4]})
        origin = [{"beat": 2, "package_id": package["package_id"], "segment_id": segment_id,
                   "receipt_id": receipt["receipt_id"]}]
        for result in results.values():
            self.assertEqual(result["beats"], [2])
            self.assertEqual(result["sources"], origin)
        print(json.dumps({"personal": results, "without_first_beat": waiting, "program": release}, ensure_ascii=False),
              flush=True)


if __name__ == "__main__":
    unittest.main()
