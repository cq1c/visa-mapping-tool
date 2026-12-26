import socket
import time
import unittest
from unittest import mock

from relay import passthrough
from relay.base import AddressInfo, Transport


def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


class SessionTest(unittest.TestCase):
    """客户端 ⇄ 中转 ⇄ 假仪器，全部走本机回环。"""

    def setUp(self):
        self.instrument = socket.create_server(('127.0.0.1', 0))
        self.instrument.settimeout(3)
        port = self.instrument.getsockname()[1]
        self.relay = passthrough._TcpPassthrough(
            'TEST', '127.0.0.1', 0, '127.0.0.1', lambda: port, lambda *a: None)
        self.relay.start()
        self.client = socket.create_connection(('127.0.0.1', self.relay.bound_port), timeout=3)
        self.target, _ = self.instrument.accept()
        self.target.settimeout(3)
        # 先走一个来回，确认两个方向都已接通
        self.client.sendall(b'*IDN?\n')
        self.assertEqual(self.target.recv(100), b'*IDN?\n')
        self.target.sendall(b'fake\n')
        self.assertEqual(self.client.recv(100), b'fake\n')

    def tearDown(self):
        self.relay.stop()
        for sock in (self.client, self.target, self.instrument):
            sock.close()

    def test_client_close_reaches_instrument(self):
        self.client.close()
        self.assertEqual(self.target.recv(100), b'')

    def test_instrument_close_reaches_client(self):
        self.target.close()
        self.assertEqual(self.client.recv(100), b'')

    def test_reply_still_arrives_after_client_half_close(self):
        self.client.sendall(b'READ?\n')
        self.client.shutdown(socket.SHUT_WR)
        self.assertEqual(self.target.recv(100), b'READ?\n')
        self.assertEqual(self.target.recv(100), b'')
        self.target.sendall(b'1.23\n')
        self.assertEqual(self.client.recv(100), b'1.23\n')

    def test_instrument_that_ignores_close_is_dropped(self):
        with mock.patch.object(passthrough, 'LINGER_TIMEOUT', 0.2):
            self.client.close()
            # 假仪器收到 FIN 后故意不关连接
            self.assertTrue(wait_until(lambda: not self.relay._live))

    def test_stop_disconnects_live_sessions(self):
        self.relay.stop()
        self.assertEqual(self.target.recv(100), b'')
        self.assertEqual(self.client.recv(100), b'')


class Vxi11StartFailureTest(unittest.TestCase):
    def test_no_listener_left_behind(self):
        info = AddressInfo(raw='', transport=Transport.VXI11, host='127.0.0.1')
        source = passthrough.Vxi11PassthroughSource(info, '127.0.0.1')
        started = []
        real_start = passthrough._TcpPassthrough.start

        def record_start(channel):
            real_start(channel)
            started.append(channel)

        # 模拟：111 端口绑不上，系统里又没有 rpcbind
        denied = mock.patch.object(passthrough.PortMapServer, 'start',
                                   side_effect=PermissionError('port 111'))
        refused = mock.patch.object(passthrough.vxi11_rpc, 'TCPPortMapperClient',
                                    side_effect=ConnectionRefusedError())
        with denied, refused, mock.patch.object(passthrough._TcpPassthrough, 'start', record_start):
            with self.assertRaises(ConnectionRefusedError):
                source.start()
        self.assertEqual(len(started), 1)
        self.assertIsNone(started[0]._server)


if __name__ == '__main__':
    unittest.main()
