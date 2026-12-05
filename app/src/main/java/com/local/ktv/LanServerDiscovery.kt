package com.local.ktv

import android.util.Log
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.SocketTimeoutException

/**
 * 在局域网里找到运行着点歌服务的电脑。
 *
 * 电视端向广播地址发一段 `ktv-lan-discover`，电脑端（`lan_server/discovery.py`）收到后**单播**应答
 * 一份与 `/api/ping` 相同的 JSON（外加 `"type":"ktv-lan-server"`）。只收单播，所以不需要
 * 组播锁（`CHANGE_WIFI_MULTICAST_STATE` / `MulticastLock`）。
 *
 * 阻塞式搜索，必须在后台线程调用。
 */
object LanServerDiscovery {
    class Found(
        @JvmField val host: String,
        @JvmField val port: Int,
        @JvmField val baseUrl: String,
        @JvmField val info: LanServerClient.ServerInfo,
    )

    /** 一个本机 IPv4 网段：地址 + 前缀长度。 */
    internal class Subnet(val address: Long, val prefix: Int) {
        fun contains(other: Long): Boolean {
            val mask = if (prefix <= 0) 0L else -1L shl (32 - prefix.coerceAtMost(32))
            return (address and mask) == (other and mask)
        }
    }

    /**
     * 搜索 [timeoutMs] 这么久，返回找到的服务（先应答的在前）。同一台电脑只保留一条。
     * 最多再向 [extraPorts] 里的端口各发一轮，方便服务换了端口时也能找到。
     * [targets] 仅用于测试：指定往哪里发探测，默认是各网卡的广播地址。
     */
    @JvmStatic
    fun search(
        ports: IntArray = intArrayOf(LanServerClient.DEFAULT_PORT),
        timeoutMs: Long = SEARCH_TIMEOUT_MS,
        targets: List<InetSocketAddress>? = null,
    ): List<Found> {
        val subnets = localSubnets()
        val found = LinkedHashMap<String, Found>()
        val probe = LanServerClient.PROBE.toByteArray(Charsets.US_ASCII)
        var socket: DatagramSocket? = null
        try {
            socket = DatagramSocket(null)
            socket.broadcast = true
            socket.soTimeout = RECEIVE_TIMEOUT_MS
            socket.bind(InetSocketAddress(0))
            val deadline = System.currentTimeMillis() + timeoutMs
            var nextProbeAt = 0L
            while (true) {
                val now = System.currentTimeMillis()
                if (now >= deadline) break
                if (now >= nextProbeAt) {
                    sendProbes(socket, probe, ports, targets)
                    // 广播可能丢包：整个窗口里至少再补发两轮。
                    nextProbeAt = now + (timeoutMs / 3).coerceAtLeast(1)
                }
                val packet = DatagramPacket(ByteArray(4096), 4096)
                try {
                    socket.receive(packet)
                } catch (_: SocketTimeoutException) {
                    continue
                }
                val entry = parseReply(packet.data, packet.length, packet.address.hostAddress.orEmpty(), subnets) ?: continue
                if (entry.baseUrl !in found) found[entry.baseUrl] = entry
            }
        } catch (error: Exception) {
            Log.w(TAG, "局域网搜索失败: ${error.message}")
        } finally {
            runCatching { socket?.close() }
        }
        return found.values.toList()
    }

    /** 向每块网卡（回环除外）的广播地址各发一份探测。 */
    private fun sendProbes(socket: DatagramSocket, probe: ByteArray, ports: IntArray, targets: List<InetSocketAddress>?) {
        if (targets != null) {
            for (target in targets) runCatching { socket.send(DatagramPacket(probe, probe.size, target)) }
            return
        }
        val targets = ArrayList<InetSocketAddress>()
        runCatching {
            val interfaces = NetworkInterface.getNetworkInterfaces() ?: return@runCatching
            for (nic in interfaces) {
                if (isLoopbackOrDown(nic)) continue
                for (address in nic.interfaceAddresses) {
                    val broadcast = address.broadcast ?: continue
                    if (broadcast !is Inet4Address) continue
                    for (port in ports) targets.add(InetSocketAddress(broadcast, port))
                }
            }
        }
        if (targets.isEmpty()) {
            // 拿不到网卡信息时退化为受限广播。
            for (port in ports) targets.add(InetSocketAddress("255.255.255.255", port))
        }
        for (target in targets) {
            runCatching { socket.send(DatagramPacket(probe, probe.size, target)) }
        }
    }

    /**
     * 解析一份应答。[source] 是应答数据报的来源地址。
     *
     * 电脑可能有多块网卡（虚拟机、代理软件的 TUN 网卡），应答的来源地址未必是电视能访问的那个；
     * 所以优先在电脑自报的地址里挑一个与电视**同网段**的，其次才用来源地址。
     */
    internal fun parseReply(
        data: ByteArray,
        length: Int,
        source: String,
        local: List<Subnet>,
    ): Found? {
        val text = String(data, 0, length, Charsets.UTF_8).trim()
        if (text.isEmpty() || !text.startsWith("{")) return null
        val json = runCatching { JSONObject(text) }.getOrNull() ?: return null
        if (json.optString("type") != LanServerClient.REPLY_TYPE) return null
        val info = LanServerClient.ServerInfo(json)
        val host = pickHost(source, info, local)
        val port = if (info.port in 1..65535) info.port else LanServerClient.DEFAULT_PORT
        return Found(host, port, "http://$host:$port", info)
    }

    internal fun pickHost(source: String, info: LanServerClient.ServerInfo, local: List<Subnet>): String {
        for (candidate in info.addresses) {
            val value = ipv4ToLong(candidate) ?: continue
            if (local.any { it.contains(value) }) return candidate
        }
        if (LanServerClient.isIPv4(source)) return source
        return info.addresses.firstOrNull(LanServerClient::isIPv4) ?: source
    }

    /** 电视自己的 IPv4 网段（回环除外）。 */
    internal fun localSubnets(): List<Subnet> {
        val result = ArrayList<Subnet>()
        runCatching {
            val interfaces = NetworkInterface.getNetworkInterfaces() ?: return@runCatching
            for (nic in interfaces) {
                if (isLoopbackOrDown(nic)) continue
                for (address in nic.interfaceAddresses) {
                    val value = ipv4ToLong(address.address) ?: continue
                    // Android 的 getNetworkPrefixLength() 返回 short。
                    result.add(Subnet(value, address.networkPrefixLength.toInt()))
                }
            }
        }
        return result
    }

    private fun isLoopbackOrDown(nic: NetworkInterface): Boolean = try {
        nic.isLoopback || !nic.isUp
    } catch (_: Exception) {
        true
    }

    internal fun ipv4ToLong(text: String): Long? {
        if (!LanServerClient.isIPv4(text)) return null
        var value = 0L
        for (part in text.split('.')) value = (value shl 8) or part.toInt().toLong()
        return value
    }

    private fun ipv4ToLong(address: InetAddress): Long? {
        val bytes = address.address
        if (bytes.size != 4) return null
        var value = 0L
        for (byte in bytes) value = (value shl 8) or (byte.toLong() and 0xFF)
        return value
    }

    private const val TAG = "LanDiscovery"
    private const val SEARCH_TIMEOUT_MS = 2_500L
    private const val RECEIVE_TIMEOUT_MS = 250
}
