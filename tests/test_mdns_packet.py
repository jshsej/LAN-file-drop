"""
LAN File Drop - 컴퓨터네트워크 HW2
담당: 최보광 (A) - mdns_packet 단위 테스트
실행: python -m unittest discover tests
"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import mdns_packet as mp  # noqa: E402

SERVICE = "_filedrop._tcp.local"


class TestNames(unittest.TestCase):
    def test_encode(self):
        self.assertEqual(mp.encode_labels(["_tcp", "local"]), b"\x04_tcp\x05local\x00")

    def test_roundtrip_korean(self):
        raw = mp.encode_labels(["보광-PC", "_filedrop", "_tcp", "local"])
        labels, end = mp.decode_labels(raw, 0)
        self.assertEqual(labels, ["보광-PC", "_filedrop", "_tcp", "local"])
        self.assertEqual(end, len(raw))

    def test_compression_pointer(self):
        # 위치 0: "local" / 위치 7: "_tcp" + 포인터(->0)  => "_tcp.local"
        data = b"\x05local\x00" + b"\x04_tcp\xc0\x00"
        labels, end = mp.decode_labels(data, 7)
        self.assertEqual(labels, ["_tcp", "local"])
        self.assertEqual(end, len(data))        # 포인터 다음 위치로 돌아와야 함

    def test_pointer_loop_rejected(self):
        with self.assertRaises(mp.PacketError):
            mp.decode_labels(b"\xc0\x00", 0)

    def test_truncated_rejected(self):
        with self.assertRaises(mp.PacketError):
            mp.decode_labels(b"\x05loc", 0)


class TestMessages(unittest.TestCase):
    def test_query(self):
        msg = mp.parse_message(mp.build_query(SERVICE))
        self.assertFalse(msg.is_response)
        self.assertEqual(msg.questions[0].name, ["_filedrop", "_tcp", "local"])
        self.assertEqual(msg.questions[0].qtype, mp.TYPE_PTR)

    def test_announce_roundtrip(self):
        data = mp.build_announce("보광-PC", SERVICE, "filedrop-abc.local", "192.168.0.12",
                                 8080, {"id": "abc", "name": "보광-PC"}, ttl=15)
        msg = mp.parse_message(data)
        self.assertTrue(msg.is_response)
        by_type = {r.rtype: r for r in msg.records}
        self.assertEqual(by_type[mp.TYPE_PTR].data, ["보광-PC", "_filedrop", "_tcp", "local"])
        self.assertFalse(by_type[mp.TYPE_PTR].cache_flush)
        self.assertEqual(by_type[mp.TYPE_SRV].data["port"], 8080)
        self.assertEqual(by_type[mp.TYPE_SRV].data["target"], ["filedrop-abc", "local"])
        self.assertTrue(by_type[mp.TYPE_SRV].cache_flush)
        self.assertEqual(by_type[mp.TYPE_TXT].data, {"id": "abc", "name": "보광-PC"})
        self.assertEqual(by_type[mp.TYPE_A].data, "192.168.0.12")
        self.assertTrue(all(r.ttl == 15 for r in msg.records))

    def test_goodbye_has_ttl_zero(self):
        data = mp.build_announce("x", SERVICE, "h.local", "10.0.0.1", 1, {}, ttl=0)
        self.assertTrue(all(r.ttl == 0 for r in mp.parse_message(data).records))

    def test_header_is_big_endian(self):
        data = mp.build_announce("x", SERVICE, "h.local", "10.0.0.1", 1, {}, ttl=1)
        _id, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", data[:12])
        self.assertEqual((flags, qd, an), (0x8400, 0, 4))

    def test_garbage_rejected(self):
        with self.assertRaises(mp.PacketError):
            mp.parse_message(b"\x00\x01")


if __name__ == "__main__":
    unittest.main()
