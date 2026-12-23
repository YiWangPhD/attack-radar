import json
import unittest
from random import Random

from radar.board import Board, Key, Packet
from radar.edge import Edge
from radar.replay import FIXTURE, run
from radar.wire import (Status, Receiver, Snapshot, DUP, LATE, UNSUPPORTED,
                        BAD_W, BAD_RPM, CONFLICT, OVERFLOW, OFFLINE)

A, B, C = Key(10, 11, 1), Key(10, 11, 2), Key(11, 11, 1)
S = Status(7)
ROSTER = {A: "self", B: "peer"}


def measurement(time=900, event=1, key=A, w=204, rpm=86, rssi=-41):
    return Packet(key, time, 16, event, w, rpm, rssi)


def pair(seq=42):
    return Board(S, ROSTER, start=41000, seq=seq).tick([
        measurement(41900, 255), measurement(41900, 0, B, 0, 255, -68)])


def receive(rx, packets):
    return [f for p in packets if (f := rx.push(p)) is not None]


class WireTests(unittest.TestCase):
    def test_vectors_both_directions(self):
        v = json.loads((FIXTURE.parent/"vectors.json").read_text())
        self.assertEqual(S.encode().hex(), v["status"])
        self.assertEqual(Status.read(bytes.fromhex(v["status"])), S)
        for name, frame in [("empty", Snapshot(42, 42000, ())), ("pair", pair())]:
            raw = [bytes.fromhex(p) for p in v[name]]
            self.assertEqual(frame.packets(S), raw)
            self.assertEqual(receive(Receiver(S), raw[::-1]), [frame])

    def test_reordering_and_duplicates(self):
        rng = Random(901)
        for n in (0, 1, 2, 20):
            row = next(run(n))
            status = Status.read(bytes.fromhex(row["status"]))
            packets = list(map(bytes.fromhex, row["notifications"]))
            self.assertEqual(len(packets), 1+2*n)
            self.assertTrue(all(len(p) == 20 for p in packets))
            for _ in range(12):
                mix = packets*2
                rng.shuffle(mix)
                frames = receive(Receiver(status), mix)
                self.assertEqual(len(frames), 1)
                self.assertEqual(frames[0].packets(status), packets)

    def test_interleave_and_gap(self):
        r = Receiver(S)
        p, q = pair(11).packets(S), pair(12).packets(S)
        self.assertEqual(receive(r, p[:2]+q[:2]+p[2:]+q[2:]), [pair(11), pair(12)])
        self.assertEqual(receive(r, pair(13).packets(S)[1:]+pair(14).packets(S)), [pair(14)])
        self.assertEqual(r.gap, 1)
        self.assertEqual(receive(r, pair(13).packets(S)), [])

    def test_reject_invalid_packets_and_recover(self):
        p = pair().packets(S)
        corrupt = bytearray(p[0])
        corrupt[13] = 99
        for invalid in ([p[0], bytes(corrupt)]+p[1:], [bytes(corrupt)]+p[1:],
                        [p[0][:5]+bytes([4])+p[0][6:]]+p[1:], [p[0][:-1]]+p[1:]):
            r = Receiver(S)
            self.assertFalse(receive(r, invalid))
            self.assertGreater(r.errors, 0)
            self.assertEqual(receive(r, pair(43).packets(S)), [pair(43)])

    def test_no_mixed_sessions_or_version(self):
        p = pair().packets(S)
        self.assertFalse(receive(Receiver(S), p[:1]+pair().packets(Status(8))[1:]))
        for bad in (b"", b"\x02"+S.encode()[1:], S.encode()[:-1]+b"\x01"):
            with self.assertRaises(ValueError):
                Status.read(bad)
        with self.assertRaises(ValueError):
            Edge(55).connect(S.encode())

    def test_sequence_wrap(self):
        r = Receiver(S)
        for seq in (65534, 65535, 0, 1):
            self.assertEqual(receive(r, pair(seq).packets(S)), [pair(seq)])
            self.assertEqual(r.gap, 0)
        self.assertFalse(receive(r, pair(65535).packets(S)))

    def test_capacity_and_unknown(self):
        s = Status(9, capacity=1)
        f = Board(s, ROSTER).tick([measurement(), measurement(key=B)])
        self.assertTrue(f.truncated)
        self.assertTrue(f.quality & OVERFLOW)
        self.assertEqual(f.counts(s), (None,)*3)
        self.assertEqual(receive(Receiver(s), f.packets(s)), [f])
        self.assertFalse(receive(Receiver(s), pair().packets(Status(9))))

    def test_bad_identity_and_reserved_flags(self):
        for offset, value in ((14+28, 1), (14+1, 255), (14+28+27, 255)):
            p = pair().packets(S)
            i, j = divmod(offset, 14)
            chunk = bytearray(p[i])
            chunk[6+j] = value
            p[i] = bytes(chunk)
            rx = Receiver(S)
            self.assertFalse(receive(rx, p))
            self.assertEqual(rx.errors, 1)


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.board = Board(S, ROSTER)

    def test_identity_and_filter(self):
        f = self.board.tick([measurement(), measurement(key=B), measurement(key=C)])
        self.assertEqual(f.counts(S), (2, 1, 2))
        self.assertEqual([r.source_id for r in f.sources], [1, 2])
        f = self.board.tick([measurement(1800, key=None)])
        self.assertTrue(f.quality & CONFLICT)
        self.assertEqual(f.counts(S), (None,)*3)
        self.assertNotIn(C, self.board.sources)

    def test_no_binding(self):
        s = Status(3, bound=False)
        f = Board(s, {B:"unknown"}).tick([measurement(key=B)])
        self.assertEqual(f.counts(s), (1, None, 1))
        self.assertEqual(receive(Receiver(s), f.packets(s)), [f])

    def test_real_zero_invalid_and_missing(self):
        f = self.board.tick([measurement(w=0, rpm=0), measurement(key=B, w=65535, rpm=255)])
        a, b = f.sources
        self.assertEqual((a.power_w, a.cadence_rpm), (0, 0))
        self.assertEqual((b.power_w, b.cadence_rpm), (None, None))
        self.assertEqual(b.quality, BAD_W | BAD_RPM)
        self.assertEqual(f.counts(S), (2, 1, 1))
        c = self.board.tick([measurement(1200, 2, B, rpm=None)]).sources[1]
        self.assertEqual(c.quality, 0)
        self.assertIsNone(c.cadence_rpm)

    def test_event_wrap_retransmission_and_late(self):
        r = self.board.tick([measurement(100, 255), measurement(200, 255),
                             measurement(300, 0, w=0), measurement(400, 254)]).sources[0]
        self.assertEqual((r.rx_count, r.sample_count), (4, 2))
        self.assertEqual(r.sums, (204, 172, -164))
        self.assertEqual(r.counts, (2, 2, 4))
        self.assertEqual(r.quality, DUP | LATE)
        self.assertEqual(r.ages, (6, 7, 7, 6))

    def test_freshness_and_offline(self):
        self.board.tick([measurement(0)])
        self.board.tick([measurement(1100)])
        r = self.board.tick([Packet(A, 2500, 80, rssi_dbm=-80)]).sources[0]
        self.assertTrue(r.visible)
        self.assertEqual((r.power_w, r.cadence_rpm, r.rssi_dbm), (None, None, -80))
        self.assertEqual(r.quality, UNSUPPORTED)
        self.assertIsNone(r.event_count)
        for _ in range(3):
            f = self.board.tick([])
        self.assertEqual(f.counts(S), (0, 0, 0))
        self.assertTrue(f.sources[0].quality & OFFLINE)
        r = self.board.tick([measurement(6100)]).sources[0]
        self.assertEqual((r.source_id, r.power_w), (1, 204))

    def test_custom_ttl_and_rssi_absence(self):
        s = Status(7, rssi=False)
        f = Board(s, ROSTER, ttl=(400, 800, 3000)).tick([measurement(500)])
        self.assertEqual(f.sources[0].counts, (1, 1, 0))
        self.assertEqual((f.sources[0].power_w, f.sources[0].cadence_rpm), (None, 86))
        self.assertIsNone(f.sources[0].rssi_dbm)
        self.assertEqual(receive(Receiver(s), f.packets(s)), [f])

    def test_empty_history_and_pause(self):
        b = self.board
        b.tick([measurement()])
        self.assertEqual(b.tick([]).sources[0].counts, (0, 0, 0))
        self.assertEqual(b.tick([], paused=True).counts(S), (None,)*3)
        self.assertIsNone(b.history[-1])
        self.assertEqual(b.tick([]).sources, ())
        for i in range(64):
            b.tick([measurement(b.start, i, w=i)])
        self.assertEqual(len(b.history), 63)
        self.assertEqual([bucket[0].sums[0] for bucket in b.history], list(range(1, 64)))

    def test_max_packets(self):
        f = self.board.tick([measurement(i, i % 256, w=65534, rpm=254, rssi=-128)
                             for i in range(256)])
        self.assertEqual(f.sources[0].counts, (255,)*3)
        self.assertTrue(f.truncated)
        self.assertEqual(receive(Receiver(S), f.packets(S)), [f])

    def test_zero_vs_carry_and_expiry(self):
        b = self.board
        b.tick([measurement(0, w=0)])
        b.tick([])
        b.tick([])
        zero, carry, stale = (bucket[0] for bucket in b.history)
        self.assertEqual([r.power_w for r in (zero, carry, stale)], [0, 0, None])
        self.assertEqual([r.counts[0] for r in (zero, carry, stale)], [1, 0, 0])
        self.assertEqual([r.sums[0] for r in (zero, carry, stale)], [0, 0, 0])

    def test_board_clock_wrap(self):
        b = Board(S, ROSTER, start=2**32-500)
        f = b.tick([measurement(2**32-10)])
        self.assertEqual(f.board_ms, 500)
        self.assertEqual(f.sources[0].ages, (5,)*4)
        self.assertEqual(receive(Receiver(S), f.packets(S)), [f])
