import unittest
from check_serve import available


class Preflight(unittest.TestCase):
    def test_conflicts(self):
        for raw in ('{"TCP":{"8090":{}}}', '{"Foreground":{"x":{"Web":{"example:8090":{}}}}}',
                    '{"TCP":{"9000":{"TCPForward":"127.0.0.1:8090"}}}', "", "bad", "[]", '{"Error":"bad"}'):
            self.assertFalse(available(raw, 8090))

    def test_clear(self):
        for raw in ("null", "{}", '{"TCP":{"5173":{}, "18090":{}}}'):
            self.assertTrue(available(raw, 8090))
