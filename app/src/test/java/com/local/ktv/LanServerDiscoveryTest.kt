package com.local.ktv

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** 局域网发现：应答解析、地址挑选，以及对着一台假服务真实收发 UDP。 */
class LanServerDiscoveryTest {
    /** 与 lan_server/discovery.py 的应答一致（多网卡电脑：代理 TUN 网卡 / WSL / 真实局域网）。 */
    private val reply = """{"ok":true,"type":"ktv-lan-server","name":"TESTPC","version":"1.0.0","port":8787,
        "addresses":["198.18.0.1","172.20.208.1","192.168.31.105"],"songs_dir":"C:\\songs","songs_cached":3,
        "downloading":[{"file":"1.ts","status":"downloading","progress":40}],
        "catalog":{"available":true,"path":"C:\\muse.db","songs":710978,"singers":138616,"error":""}}"""

    private fun subnet(address: String, prefix: Int) = LanServerDiscovery.Subnet(LanServerDiscovery.ipv4ToLong(address)!!, prefix)

    @Test
    fun parseReply_readsEverythingTheServerReports() {
        val bytes = reply.toByteArray()
        val found = LanServerDiscovery.parseReply(bytes, bytes.size, "192.168.31.105", emptyList())
        assertNotNull(found)
        assertEquals("TESTPC", found!!.info.name)
        assertEquals("1.0.0", found.info.version)
        assertEquals(8787, found.port)
        assertEquals("192.168.31.105", found.host)
        assertEquals("http://192.168.31.105:8787", found.baseUrl)
        assertEquals(listOf("198.18.0.1", "172.20.208.1", "192.168.31.105"), found.info.addresses)
        assertEquals(710978, found.info.songs)
        assertEquals(138616, found.info.singers)
        assertEquals(3, found.info.songsCached)
        assertEquals("C:\\muse.db", found.info.catalogPath)
        assertEquals("曲库 710978 首", found.info.summary())
    }

    @Test
    fun parseReply_ignoresForeignDatagrams() {
        val garbage = "hello".toByteArray()
        assertNull(LanServerDiscovery.parseReply(garbage, garbage.size, "192.168.1.2", emptyList()))
        val wrongType = """{"type":"something-else","name":"x"}""".toByteArray()
        assertNull(LanServerDiscovery.parseReply(wrongType, wrongType.size, "192.168.1.2", emptyList()))
        val truncated = reply.toByteArray()
        assertNull(LanServerDiscovery.parseReply(truncated, 20, "192.168.1.2", emptyList()))
    }

    @Test
    fun pickHost_prefersAnAddressInTheTvsOwnSubnet() {
        val info = LanServerClient.ServerInfo(JSONObject(reply))
        // 电视在 192.168.31.x：即使应答来自代理网卡的假地址，也挑同网段的那个。
        val tv = listOf(subnet("192.168.31.7", 24), subnet("10.0.0.9", 8))
        assertEquals("192.168.31.105", LanServerDiscovery.pickHost("198.18.0.1", info, tv))
        // 电视在 172.20.x（和 WSL 网桥同段）→ 选它。
        assertEquals("172.20.208.1", LanServerDiscovery.pickHost("198.18.0.1", info, listOf(subnet("172.20.9.9", 16))))
    }

    @Test
    fun pickHost_fallsBackToTheSenderThenToAnyIpv4() {
        val info = LanServerClient.ServerInfo(JSONObject(reply))
        val elsewhere = listOf(subnet("10.1.2.3", 24))
        assertEquals("198.18.0.1", LanServerDiscovery.pickHost("198.18.0.1", info, elsewhere))
        // 来源是 IPv6 时用电脑自报的第一个 IPv4。
        assertEquals("198.18.0.1", LanServerDiscovery.pickHost("fe80::1", info, elsewhere))
        // 什么都没有：只能用来源地址。
        val bare = LanServerClient.ServerInfo(JSONObject("""{"type":"ktv-lan-server","port":8787}"""))
        assertEquals("fe80::1", LanServerDiscovery.pickHost("fe80::1", bare, emptyList()))
    }

    @Test
    fun subnetMasksFollowThePrefixLength() {
        val lan = subnet("192.168.31.105", 24)
        assertTrue(lan.contains(LanServerDiscovery.ipv4ToLong("192.168.31.7")!!))
        assertFalse(lan.contains(LanServerDiscovery.ipv4ToLong("192.168.30.7")!!))
        assertTrue(subnet("10.1.2.3", 8).contains(LanServerDiscovery.ipv4ToLong("10.200.0.1")!!))
        assertTrue(subnet("10.1.2.3", 0).contains(LanServerDiscovery.ipv4ToLong("8.8.8.8")!!))
        assertTrue(subnet("10.1.2.3", 32).contains(LanServerDiscovery.ipv4ToLong("10.1.2.3")!!))
        assertFalse(subnet("10.1.2.3", 32).contains(LanServerDiscovery.ipv4ToLong("10.1.2.4")!!))
        assertEquals(0xC0A81F69L, LanServerDiscovery.ipv4ToLong("192.168.31.105"))
        assertNull(LanServerDiscovery.ipv4ToLong("nas.local"))
    }

    @Test
    fun search_reallyTalksUdpToAResponder() {
        val responder = DatagramSocket(InetSocketAddress("127.0.0.1", 0))
        val probed = CountDownLatch(1)
        val thread = Thread {
            runCatching {
                val packet = DatagramPacket(ByteArray(2048), 2048)
                responder.receive(packet)
                if (String(packet.data, 0, packet.length, Charsets.US_ASCII).contains(LanServerClient.PROBE)) {
                    probed.countDown()
                    // 只自报一个 TEST-NET 地址：它不会与任何真实网卡同网段，于是挑地址的结果是确定的。
                    val bytes = reply.replace("\"198.18.0.1\",\"172.20.208.1\",\"192.168.31.105\"", "\"192.0.2.10\"").toByteArray()
                    responder.send(DatagramPacket(bytes, bytes.size, packet.socketAddress))
                }
            }
        }
        thread.start()
        try {
            val target = responder.localSocketAddress as InetSocketAddress
            val found = LanServerDiscovery.search(timeoutMs = 1_200, targets = listOf(target))
            assertTrue("responder never got the probe", probed.await(2, TimeUnit.SECONDS))
            assertEquals(1, found.size)
            assertEquals("TESTPC", found[0].info.name)
            // 没有同网段的地址：退回应答的来源地址（127.0.0.1）。
            assertEquals("127.0.0.1", found[0].host)
            assertEquals("http://127.0.0.1:8787", found[0].baseUrl)
            assertEquals(710978, found[0].info.songs)
        } finally {
            responder.close()
            thread.join(2_000)
        }
    }
}
