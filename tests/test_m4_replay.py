import unittest
from tools.replay_m4 import replay


class MeterReplay(unittest.TestCase):
    packet = ("seq=12 ms=12000 ant=0 state=2 ok=1 sid=222 bound=1 channels=3/2 scope=2 "
              "counts=1/0/1 mask=1 A=1,1,16,5,0,0,0,-78,11500,11500,11500,11500,0,1,0,1,"
              + "000001" + "0"*58 + ",-78,1 B=0,0,-1,-1,64,-999,-999,-999,-1,-1,-1,-1,"
              + "0,0,0,0," + "0"*64 + ",0,0")

    def test_zero_is_present(self):
        line, = replay([self.packet])
        self.assertIn("1/0/1 A 0/0/-78", line)
        self.assertIn("B --/--/--", line)

    def test_bad_frames(self):
        for bad in (self.packet.replace("mask=1", "mask=2"),
                    self.packet.replace("1/0/1", "1/1/1"),
                    self.packet.replace("11500", "9000"),
                    self.packet.replace("000001", "000000"),
                    self.packet.replace("ok=1", "ok=0")):
            with self.assertRaises(ValueError):
                list(replay([bad]))
        with self.assertRaises(ValueError):
            list(replay([self.packet, self.packet]))

    def test_unknown(self):
        line, = replay([self.packet.replace("1/0/1 mask=1", "-1/-1/-1 mask=-1")])
        self.assertIn("unknown", line)
