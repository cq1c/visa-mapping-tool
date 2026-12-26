import unittest

from visa_mapping import rpc
from visa_mapping.portmap import PortMapServer

PROG, VERS = 0x0607AF, 1
KEY = (PROG, VERS, rpc.IPPROTO_TCP)


def call(server, proc, port, from_local):
    """发一个 portmap 调用，返回结果里的那个整数。"""
    packer = rpc.PortMapperPacker()
    null = (rpc.AUTH_NULL, rpc.make_auth_null())
    packer.pack_callheader(7, rpc.PMAP_PROG, rpc.PMAP_VERS, proc, null, null)
    packer.pack_mapping((*KEY, port))
    reply = server._handle_call(packer.get_buf(), from_local)
    unpacker = rpc.PortMapperUnpacker(reply)
    unpacker.unpack_replyheader()
    return unpacker.unpack_uint()


class PortMapAccessTest(unittest.TestCase):
    def setUp(self):
        self.server = PortMapServer()
        self.server.mappings[KEY] = 1000

    def test_remote_cannot_set(self):
        self.assertEqual(call(self.server, rpc.PMAPPROC_SET, 2000, from_local=False), 0)
        self.assertEqual(self.server.mappings[KEY], 1000)

    def test_remote_cannot_unset(self):
        self.assertEqual(call(self.server, rpc.PMAPPROC_UNSET, 0, from_local=False), 0)
        self.assertEqual(self.server.mappings[KEY], 1000)

    def test_remote_can_look_up(self):
        self.assertEqual(call(self.server, rpc.PMAPPROC_GETPORT, 0, from_local=False), 1000)

    def test_local_can_set_and_unset(self):
        self.assertEqual(call(self.server, rpc.PMAPPROC_SET, 2000, from_local=True), 1)
        self.assertEqual(self.server.mappings[KEY], 2000)
        self.assertEqual(call(self.server, rpc.PMAPPROC_UNSET, 0, from_local=True), 1)
        self.assertNotIn(KEY, self.server.mappings)


if __name__ == '__main__':
    unittest.main()
