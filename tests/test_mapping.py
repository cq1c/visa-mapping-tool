import functools
import socket
import threading
import time
import unittest
from unittest import mock

from visa_mapping import PROTOCOLS, Mapping, MappingError, Transport, make_passthrough_source, parse_address, passthrough, rpc
from visa_mapping.portmap import PortMapServer

CORE = (0x0607AF, 1, rpc.IPPROTO_TCP)
ASYNC = (0x0607B0, 1, rpc.IPPROTO_TCP)


def free_port(host='127.0.0.1'):
    with socket.socket() as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


class Echo:
    """假的目标设备：收到什么前面加上自己的名字送回去。"""

    def __init__(self, name=b'', host='127.0.0.1'):
        self.name = name
        self.listener = socket.create_server((host, 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._echo, args=(conn,), daemon=True).start()

    def _echo(self, conn):
        with conn:
            while data := conn.recv(4096):
                conn.sendall(self.name + data)

    def close(self):
        self.listener.shutdown(socket.SHUT_RDWR)
        self.listener.close()


def ask(port, data=b'hello', host='127.0.0.1'):
    with socket.create_connection((host, port), timeout=3) as sock:
        sock.sendall(data)
        return sock.recv(4096)


class MappingTest(unittest.TestCase):
    def setUp(self):
        self.device = Echo()
        self.addCleanup(self.device.close)

    def mapping(self, protocol='rdp', **kw):
        kw = {'target_port': self.device.port, 'listen_port': free_port(), 'listen_host': '127.0.0.1', **kw}
        m = Mapping(protocol, '127.0.0.1', **kw)
        self.addCleanup(m.stop)
        return m

    def test_forwards_and_lists_clients(self):
        for protocol in ('hislip', 'socket', 'rdp', 'vnc', 'ssh', 'tcp'):
            with self.subTest(protocol):
                m = self.mapping(protocol)
                self.assertFalse(m.running)
                m.start()
                self.assertTrue(m.running)
                with socket.create_connection(('127.0.0.1', m.listen_port), timeout=3) as sock:
                    sock.sendall(b'hello')
                    self.assertEqual(sock.recv(100), b'hello')
                    self.assertEqual(m.clients, ['127.0.0.1:%d' % sock.getsockname()[1]])
                self.assertTrue(wait_until(lambda: not m.clients))

    def test_can_restart_on_the_same_port(self):
        m = self.mapping()
        for _ in range(2):
            m.start()
            self.assertEqual(ask(m.listen_port), b'hello')
            m.stop()
            self.assertFalse(m.running)
            with self.assertRaises(OSError):
                ask(m.listen_port)

    def test_unreachable_target_is_reported_until_it_comes_back(self):
        port = free_port()
        m = self.mapping(target_port=port)
        m.start()  # 目标不在线也能启动
        self.assertEqual(m.error, '')
        with socket.create_connection(('127.0.0.1', m.listen_port), timeout=3) as sock:
            self.assertEqual(sock.recv(100), b'')
        self.assertIn(f'127.0.0.1:{port} 连接失败', m.error)
        m.target_port = self.device.port
        self.assertEqual(ask(m.listen_port), b'hello')
        self.assertEqual(m.error, '')

    def test_occupied_port(self):
        with self.assertRaisesRegex(MappingError, f'端口 {self.device.port} 已经被占用'):
            self.mapping(target_port=1, listen_port=self.device.port).start()

    def test_address_that_is_not_ours(self):
        with self.assertRaisesRegex(MappingError, '没有 192.0.2.1 这个地址'):
            self.mapping(listen_host='192.0.2.1').start()

    def test_refuses_to_map_to_itself(self):
        port = free_port()
        for listen_host in ('', '0.0.0.0', '127.0.0.1'):
            m = Mapping('tcp', 'localhost', target_port=port, listen_host=listen_host)
            self.assertEqual(m.listen_port, port)  # 自定义端口：本机默认和目标一样
            with self.subTest(listen_host), self.assertRaisesRegex(MappingError, '自己连自己'):
                m.start()

    def test_rejects_bad_values(self):
        for args, kw, text in [
            (('ftp', '10.0.0.2'), {}, '没有协议'),
            (('rdp', ' '), {}, '要填目标设备'),
            (('rdp', 'TCPIP::10.0.0.2::INSTR'), {}, '只填 IP 或主机名'),
            (('rdp', 'http://10.0.0.2/'), {}, '只填 IP 或主机名'),
            (('tcp', '10.0.0.2'), {}, '要填目标端口'),
            (('rdp', '10.0.0.2'), {'listen_port': 70000}, '本机端口要在 1–65535 之间'),
        ]:
            with self.subTest(args), self.assertRaisesRegex(MappingError, text):
                Mapping(*args, **kw)


class AddressTest(unittest.TestCase):
    """客户端用的地址；VISA 的那几种能原样解析回来。"""

    def test_default_ports(self):
        shown = {key: Mapping(key, '10.0.0.2').address('10.0.0.5') for key in PROTOCOLS if key != 'tcp'}
        self.assertEqual(shown, {
            'vxi11': 'TCPIP::10.0.0.5::inst0::INSTR',
            'hislip': 'TCPIP::10.0.0.5::hislip0::INSTR',
            'socket': 'TCPIP::10.0.0.5::5025::SOCKET',
            'rdp': '10.0.0.5:13389',
            'vnc': '10.0.0.5::15900',
            'ssh': '10.0.0.5:10022',
        })
        for key in ('vxi11', 'hislip', 'socket'):
            self.assertEqual(parse_address(shown[key]).transport, Transport(key))

    def test_changed_hislip_port_is_in_the_address(self):
        address = Mapping('hislip', '10.0.0.2', listen_port=4881).address('10.0.0.5')
        self.assertEqual(address, 'TCPIP::10.0.0.5::hislip0,4881::INSTR')
        self.assertEqual(parse_address(address).port, 4881)

    def test_vxi11_ports_are_fixed(self):
        m = Mapping('vxi11', '10.0.0.2', target_port=5, listen_port=6)
        self.assertEqual((m.target_port, m.listen_port), (111, 111))

    def test_from_visa_addresses(self):
        m = make_passthrough_source(parse_address('TCPIP::10.0.0.5::6000::SOCKET'), parse_address('TCPIP::10.0.0.2::5025::SOCKET'))
        self.assertEqual((m.protocol.key, m.listen_host, m.listen_port, m.target, m.target_port), ('socket', '', 6000, '10.0.0.2', 5025))
        m = make_passthrough_source(parse_address('TCPIP::127.0.0.1::INSTR'), parse_address('TCPIP::10.0.0.2::INSTR'))
        self.assertEqual((m.protocol.key, m.listen_host), ('vxi11', '127.0.0.1'))


class Vxi11Test(unittest.TestCase):
    """portmap 换一个不要权限的端口：假仪器在 127.0.0.2，本机映射在 127.0.0.1。"""

    def setUp(self):
        try:
            port = free_port('127.0.0.2')
        except OSError:
            self.skipTest('这个系统只有 127.0.0.1 一个回环地址')
        for patcher in (
            mock.patch.object(rpc, 'PMAP_PORT', port),
            mock.patch.object(passthrough, 'PortMapServer', functools.partial(PortMapServer, port=port)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.scope = self.instrument('127.0.0.2', b'scope ')

    def instrument(self, host, name):
        core, abort, portmap = Echo(name, host), Echo(name, host), PortMapServer(host, rpc.PMAP_PORT)
        portmap.mappings.update({CORE: core.port, ASYNC: abort.port})
        portmap.start()
        for close in (core.close, abort.close, portmap.stop):
            self.addCleanup(close)
        return portmap

    def mapping(self, target, listen_host='127.0.0.1'):
        m = Mapping('vxi11', target, listen_host=listen_host)
        self.addCleanup(m.stop)
        return m

    def core_port(self, host='127.0.0.1'):
        client = rpc.TCPPortMapperClient(host)
        try:
            return client.get_port((*CORE, 0))
        finally:
            client.close()

    def test_client_finds_the_channel_through_the_portmap(self):
        m = self.mapping('127.0.0.2')
        m.start()
        port = self.core_port()
        self.assertNotIn(port, (0, self.scope.mappings[CORE]))
        self.assertEqual(ask(port), b'scope hello')
        m.stop()
        with self.assertRaises(OSError):
            self.core_port()

    def test_second_mapping_does_not_take_over_the_first(self):
        try:
            self.instrument('127.0.0.3', b'other ')
        except OSError:
            self.skipTest('这个系统没有 127.0.0.3')
        first, second = self.mapping('127.0.0.2'), self.mapping('127.0.0.3')
        first.start()
        with self.assertRaisesRegex(MappingError, '已经有一个 VXI-11 服务'):
            second.start()
        self.assertEqual(ask(self.core_port()), b'scope hello')  # 还是原来那台
        first.stop()
        second.start()
        self.assertEqual(ask(self.core_port()), b'other hello')

    def test_stale_registration_is_replaced(self):
        """系统的 portmap 里留着上次没注销的端口。"""
        system = PortMapServer('127.0.0.1', rpc.PMAP_PORT)
        system.mappings[CORE] = free_port()
        system.start()
        self.addCleanup(system.stop)
        m = self.mapping('127.0.0.2')
        m.start()
        self.assertEqual(ask(self.core_port()), b'scope hello')
        m.stop()
        self.assertEqual(system.mappings, {})

    def test_instrument_without_vxi11(self):
        self.scope.mappings.clear()
        m = self.mapping('127.0.0.2')
        m.start()
        with socket.create_connection(('127.0.0.1', self.core_port()), timeout=3) as sock:
            self.assertEqual(sock.recv(100), b'')
        self.assertIn('未注册 VXI-11', m.error)


class PortMapStopTest(unittest.TestCase):
    def test_stop_releases_the_port_while_a_client_is_connected(self):
        port = free_port()
        server = PortMapServer('127.0.0.1', port)
        server.start()
        with mock.patch.object(rpc, 'PMAP_PORT', port):
            client = rpc.TCPPortMapperClient('127.0.0.1')
        self.addCleanup(client.close)
        self.assertEqual(client.get_port((*CORE, 0)), 0)  # 确实连上了，不关
        started = time.monotonic()
        server.stop()
        self.assertLess(time.monotonic() - started, 1.5)
        again = PortMapServer('127.0.0.1', port)
        again.start()  # TCP、UDP 都放掉了
        again.stop()

    def test_failed_start_releases_the_tcp_port(self):
        port = free_port()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.bind(('127.0.0.1', port))
            with self.assertRaises(OSError):
                PortMapServer('127.0.0.1', port).start()
            socket.create_server(('127.0.0.1', port)).close()


if __name__ == '__main__':
    unittest.main()
