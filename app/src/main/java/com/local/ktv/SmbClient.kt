package com.local.ktv

import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.Closeable
import java.io.IOException
import java.io.InputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.security.SecureRandom
import java.util.Arrays

/**
 * 内建的 SMB 2/3 客户端（**只读**）—— 电视直连 NAS / 电脑上的共享目录，不依赖任何第三方库。
 *
 * 实现范围就是点歌需要的几步：协商 → NTLMv2 登录 → 连共享 → 列目录 / 读文件。
 *
 * - 方言 2.0.2 / 2.1 / 3.0 / 3.0.2（不含 3.1.1：它多一套预认证完整性哈希，这里用不上）；
 * - 只要用账号登录（不是来宾）就**一律签名**：2.x 用 HMAC-SHA256，3.x 用 AES-CMAC，
 *   并校验服务端每个应答的签名 —— 即使服务器没强制也签，防止协商被降级后内容被篡改；
 * - 来宾会话（没填账号密码）没有密钥，不签也不验；
 * - 服务端要求**加密**传输（Samba 的 `smb encrypt = required`）时拒绝连接 —— 播放还得边解密边喂，
 *   老盒子吃不消，也没必要；
 * - 不支持 SMB1（2017 年以后的路由器 / NAS 默认都关了）。
 *
 * 结构布局与登录流程对照 impacket（`smb3structs.py` / `ntlm.py` / `smbserver.py`）逐字段移植；
 * `app/src/test/smb/smb_test_server.py` 用 impacket 自己的 NTLM 校验、HMAC-SHA256 和 AES-CMAC 验收这里发出的每个包。
 *
 * 线程：所有请求都在一把锁后面排队（一个连接、一次一个请求），所以多个线程可以共用同一个实例；
 * [connect] 及任何读写都是阻塞的，**只能在后台线程调用**。
 */
class SmbClient(
    @JvmField val host: String,
    @JvmField val share: String,
    @JvmField val user: String,
    @JvmField val password: String,
    /** 账号所在域 / 工作组；留空则用服务器在登录质询里自报的名字（和 Windows 客户端一致）。 */
    @JvmField val domain: String = "",
    @JvmField val port: Int = DEFAULT_PORT,
    private val connectTimeoutMs: Int = CONNECT_TIMEOUT_MS,
    private val readTimeoutMs: Int = READ_TIMEOUT_MS,
    private val random: SecureRandom = SecureRandom(),
) : Closeable {
    class SmbException(message: String, @JvmField val status: Long = 0) : IOException(message)

    /** 目录里的一项。 */
    class Entry(@JvmField val name: String, @JvmField val isDirectory: Boolean, @JvmField val size: Long)

    private class Reply(
        @JvmField val status: Long,
        @JvmField val flags: Long,
        @JvmField val sessionId: Long,
        @JvmField val treeId: Long,
        @JvmField val body: ByteArray,
        /** 整个应答包（含 64 字节头），验签用。 */
        @JvmField val raw: ByteArray,
    )

    private class Handle(
        @JvmField val id: ByteArray,
        @JvmField val size: Long,
        @JvmField val attributes: Long,
        /** 打开它时的会话代号；连接重建过句柄就作废了。 */
        @JvmField val generation: Int,
    )

    /** 共享上的一个文件，只读、可随机访问（播放器拖动进度条就是靠它）。 */
    inner class RemoteFile internal constructor(
        private val id: ByteArray,
        @JvmField val size: Long,
        /** 打开它时的会话代号；连接重建过句柄就作废了。 */
        private val generation: Int,
    ) : InputStream() {
        private var position = 0L
        private var closed = false

        fun position(): Long = position

        /** 跳到指定偏移（不产生网络请求；下一次 read 才从那里开始读）。 */
        fun seek(offset: Long) {
            position = offset.coerceIn(0L, Long.MAX_VALUE)
        }

        override fun read(): Int {
            val one = ByteArray(1)
            val count = read(one, 0, 1)
            return if (count <= 0) -1 else one[0].toInt() and 0xFF
        }

        override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
            if (closed) throw IOException("SMB 文件已关闭")
            if (length == 0) return 0
            if (position >= size) return -1
            val want = minOf(minOf(length.toLong(), readChunkSize), size - position).toInt()
            val chunk = readChunk(id, generation, position, want)
            if (chunk.isEmpty()) return -1
            System.arraycopy(chunk, 0, buffer, offset, chunk.size)
            position += chunk.size
            return chunk.size
        }

        override fun available(): Int = (size - position).coerceIn(0L, Int.MAX_VALUE.toLong()).toInt()

        override fun close() {
            if (closed) return
            closed = true
            runCatching { closeHandle(id, generation) }
        }
    }

    private val lock = Any()
    private var socket: Socket? = null
    private var input: BufferedInputStream? = null
    private var output: BufferedOutputStream? = null
    private val clientGuid = ByteArray(16).also { random.nextBytes(it) }
    private var messageId = 0L
    private var sessionId = 0L
    private var treeId = 0L
    private var dialect = 0
    private var readChunkSize = READ_CHUNK.toLong()
    private var signingRequired = false
    private var sessionGeneration = 0
    /** 懒创建：来宾会话一辈子用不到它。 */
    private var signer: SmbCrypto.Signer? = null

    /** 已完成登录并连上共享。 */
    @Volatile
    var isConnected: Boolean = false
        private set

    /** 实际协商到的方言，例如 `0x0302`；还没连上为 0。 */
    fun dialect(): Int = dialect

    /** 服务器是否强制签名（不是「有没有签」，来宾会话即使服务器强制也不签）。 */
    fun isSigningRequired(): Boolean = signingRequired

    /** 建立连接：协商、登录、连共享。幂等（已连上直接返回）。 */
    fun connect() {
        synchronized(lock) {
            if (socket != null && isConnected) return
            try {
                openSession()
            } catch (error: Exception) {
                dropConnection()
                throw error
            }
        }
    }

    override fun close() {
        synchronized(lock) {
            val current = socket ?: return
            if (isConnected) {
                runCatching {
                    transact(COMMAND_TREE_DISCONNECT, disconnectBody(), treeId)
                    transact(COMMAND_LOGOFF, disconnectBody(), 0)
                }
            }
            runCatching { current.close() }
            dropConnection()
        }
    }

    // ── 对外：目录与文件 ────────────────────────────────────────────────────

    /** 目录里的一项；不存在返回 null。 */
    fun stat(path: String): Entry? = withSession {
        val handle = create(path, directory = true)
            ?: create(path, directory = false)
            ?: return@withSession null
        closeHandle(handle.id, handle.generation)
        Entry(path.trim('/').substringAfterLast('/'), handle.attributes and FILE_ATTRIBUTE_DIRECTORY != 0L, handle.size)
    }

    fun exists(path: String): Boolean = stat(path) != null

    fun fileSize(path: String): Long? = withSession {
        val handle = create(path, directory = false) ?: return@withSession null
        closeHandle(handle.id, handle.generation)
        handle.size
    }

    /**
     * 列出目录（不含 `.` 和 `..`）。目录不存在时抛 [SmbException]。
     * 结果是一次性收齐的，只适合界面浏览这类小目录；扫整盘请用 [scan]。
     */
    fun list(path: String): List<Entry> {
        val result = ArrayList<Entry>()
        scan(path) { result.add(it); true }
        return result
    }

    /**
     * 流式枚举目录：每解析完一项就回调一次（在 SMB 锁内、调用线程上执行），
     * 回调返回 false 立即停止。几万、几十万个文件的共享也不会把整棵目录装进内存。
     *
     * @return 是否完整枚举完（没被回调叫停）
     */
    fun scan(path: String, visitor: (Entry) -> Boolean): Boolean = withSession {
        val directory = create(path, directory = true)
            ?: throw SmbException("共享里的路径不存在：${displayPath(path)}", STATUS_OBJECT_PATH_NOT_FOUND)
        try {
            queryDirectory(directory.id, visitor)
        } finally {
            runCatching { closeHandle(directory.id, directory.generation) }
        }
    }

    /** 以只读方式打开文件；不存在抛 [SmbException]。 */
    fun open(path: String): RemoteFile = withSession {
        val handle = create(path, directory = false)
            ?: throw SmbException("共享里的文件不存在：${displayPath(path)}", STATUS_OBJECT_NAME_NOT_FOUND)
        RemoteFile(handle.id, handle.size, handle.generation)
    }

    /** 给人看的共享路径，例如 `192.168.31.20/music/周杰伦`。 */
    fun displayPath(path: String): String =
        "$host/$share" + path.trim('/').let { if (it.isEmpty()) "" else "/$it" }

    override fun toString(): String = "SmbClient($host/$share user=${user.ifEmpty { "来宾" }})"

    // ── 会话建立 ───────────────────────────────────────────────────────────

    private fun openSession() {
        val fresh = Socket()
        fresh.soTimeout = readTimeoutMs
        fresh.tcpNoDelay = true
        try {
            fresh.connect(InetSocketAddress(host, port), connectTimeoutMs)
        } catch (error: IOException) {
            runCatching { fresh.close() }
            throw SmbException("连不上 $host:$port（${error.message ?: "超时"}）")
        }
        socket = fresh
        input = BufferedInputStream(fresh.getInputStream(), 64 * 1024)
        output = BufferedOutputStream(fresh.getOutputStream(), 8 * 1024)
        messageId = 0
        sessionId = 0
        treeId = 0
        dialect = 0
        readChunkSize = READ_CHUNK.toLong()
        signingRequired = false
        sessionGeneration++
        signer = null

        negotiate()
        login()
        connectTree()
        isConnected = true
    }

    private fun dropConnection() {
        runCatching { socket?.close() }
        socket = null
        input = null
        output = null
        isConnected = false
    }

    private fun negotiate() {
        val dialects = intArrayOf(DIALECT_302, DIALECT_30, DIALECT_21, DIALECT_002)
        // StructureSize 36 | DialectCount 2 | SecurityMode 2 | Reserved 2 | Capabilities 4 | ClientGuid 16 | ClientStartTime 8 | 方言列表
        val body = ByteArray(36 + dialects.size * 2)
        Le.p16(body, 0, 36)
        Le.p16(body, 2, dialects.size)
        Le.p16(body, 4, SMB2_NEGOTIATE_SIGNING_ENABLED) // 能签；除非服务端强制，否则由登录后有没有密钥决定
        Le.p32(body, 8, 0) // Capabilities：不要 DFS / 多通道 / 大 MTU
        System.arraycopy(clientGuid, 0, body, 12, 16)
        dialects.forEachIndexed { index, value -> Le.p16(body, 36 + index * 2, value) }

        val reply = transact(COMMAND_NEGOTIATE, body, tree = 0)
        expectSuccess(reply)
        if (reply.body.size < 64) throw SmbException("NEGOTIATE 响应不完整")
        val securityMode = Le.u16(reply.body, 2)
        dialect = Le.u16(reply.body, 4)
        if (dialect == 0 || dialect == 0xFFFF) throw SmbException("服务器拒绝了所有 SMB 2/3 方言")
        readChunkSize = minOf(READ_CHUNK.toLong(), Le.u32(reply.body, 32))
        signingRequired = securityMode and SMB2_NEGOTIATE_SIGNING_REQUIRED != 0
    }

    private fun login() {
        val auth = NtlmAuth(user, password, domain, random = random)
        var reply = sendSessionSetup(spnegoNegTokenInit(auth.negotiate()))
        if (reply.status == STATUS_MORE_PROCESSING_REQUIRED) {
            // 会话号由服务器在第一条应答里分配，第二条登录请求必须带上
            sessionId = reply.sessionId
            val challenge = NtlmAuth.findChallenge(securityBuffer(reply))
                ?: throw SmbException("服务器没有返回 NTLM 质询（登录方式不兼容）")
            val authenticate = auth.authenticate(challenge)
            // 会话密钥在算 AUTHENTICATE 时就有了：用它给这最后一条登录请求和之后的每个包签名
            if (auth.hasCredentials) {
                signer = SmbCrypto.Signer(dialect, auth.sessionKey)
            }
            reply = sendSessionSetup(spnegoNegTokenResp(authenticate))
        }
        expectSuccess(reply)
        sessionId = reply.sessionId
        val sessionFlags = if (reply.body.size >= 4) Le.u16(reply.body, 2) else 0
        if (sessionFlags and SMB2_SESSION_FLAG_ENCRYPT_DATA != 0 &&
            sessionFlags and (SMB2_SESSION_FLAG_IS_GUEST or SMB2_SESSION_FLAG_IS_NULL) == 0
        ) {
            throw SmbException("该共享要求 SMB 加密传输，电视端暂不支持")
        }
        if (sessionFlags and (SMB2_SESSION_FLAG_IS_GUEST or SMB2_SESSION_FLAG_IS_NULL) != 0) {
            // 来宾 / 匿名会话：服务器没有可用的密钥，不会验我们的签名，也不会给自己的应答签名
            signer = null
        }
    }

    private fun sendSessionSetup(token: ByteArray): Reply {
        // StructureSize 25 | Flags 1 | SecurityMode 1 | Capabilities 4 | Channel 4 | Offset 2 | Length 2 | PreviousSessionId 8 | 安全缓冲
        // （Flags / SecurityMode 各只有 1 字节，固定部分共 24 字节 —— 对照 Linux 内核 fs/smb/common/smb2pdu.h 的 smb2_sess_setup_req）
        val body = ByteArray(24 + token.size)
        Le.p16(body, 0, 25)
        body[4] = (if (signingRequired) SMB2_NEGOTIATE_SIGNING_REQUIRED else SMB2_NEGOTIATE_SIGNING_ENABLED).toByte()
        Le.p16(body, 12, 88) // SecurityBufferOffset = 64 字节头 + 24
        Le.p16(body, 14, token.size)
        System.arraycopy(token, 0, body, 24, token.size)
        return transact(COMMAND_SESSION_SETUP, body, tree = 0)
    }

    private fun connectTree() {
        val path = "\\\\$host\\$share".toByteArray(Charsets.UTF_16LE)
        val body = ByteArray(8 + path.size)
        Le.p16(body, 0, 9)
        Le.p16(body, 4, 72) // BufferOffset = 64 + 8
        Le.p16(body, 6, path.size)
        System.arraycopy(path, 0, body, 8, path.size)
        val reply = transact(COMMAND_TREE_CONNECT, body, tree = 0)
        expectSuccess(reply)
        treeId = reply.treeId
        val shareType = if (reply.body.size > 2) reply.body[2].toInt() and 0xFF else SMB2_SHARE_TYPE_DISK
        if (shareType != SMB2_SHARE_TYPE_DISK) throw SmbException("\\\\$host\\$share 不是文件共享")
    }

    // ── 文件操作 ───────────────────────────────────────────────────────────

    /** 打开句柄。「不存在」的几种状态都返回 null（目录不存在 / 文件不存在 / 类型不符）。 */
    private fun create(path: String, directory: Boolean): Handle? {
        val name = toSmbPath(path)
        val body = ByteArray(56 + name.size)
        Le.p16(body, 0, 57)
        Le.p32(body, 4, SMB2_IMPERSONATION_IMPERSONATION)
        Le.p32(body, 24, FILE_READ_DATA or FILE_READ_ATTRIBUTES or SYNCHRONIZE)
        Le.p32(body, 28, FILE_ATTRIBUTE_NORMAL)
        Le.p32(body, 32, FILE_SHARE_READ or FILE_SHARE_WRITE or FILE_SHARE_DELETE)
        Le.p32(body, 36, FILE_OPEN)
        Le.p32(body, 40, FILE_SYNCHRONOUS_IO_NONALERT or (if (directory) FILE_DIRECTORY_FILE else 0L))
        Le.p16(body, 44, 120) // NameOffset = 64 + 56
        Le.p16(body, 46, name.size)
        System.arraycopy(name, 0, body, 56, name.size)
        val reply = transact(COMMAND_CREATE, body, treeId)
        if (reply.status in NOT_FOUND) return null
        if (directory && reply.status == STATUS_NOT_A_DIRECTORY) return null
        if (!directory && reply.status == STATUS_FILE_IS_A_DIRECTORY) return null
        expectSuccess(reply)
        if (reply.body.size < 88) throw SmbException("CREATE 响应不完整")
        val id = reply.body.copyOfRange(64, 80)
        val attributes = Le.u32(reply.body, 56)
        if (!directory && attributes and FILE_ATTRIBUTE_DIRECTORY != 0L) {
            // 有的服务器打开目录时不报 STATUS_FILE_IS_A_DIRECTORY 而是照样给句柄：按「不是文件」处理
            runCatching { closeHandle(id, sessionGeneration) }
            return null
        }
        return Handle(id, Le.u64(reply.body, 48), attributes, sessionGeneration)
    }

    /** 关句柄只是收尾：文件可能刚被别人删掉、会话可能刚重建，失败都不算错误。 */
    private fun closeHandle(id: ByteArray, generation: Int) {
        if (generation != sessionGeneration) return
        val body = ByteArray(24)
        Le.p16(body, 0, 24)
        System.arraycopy(id, 0, body, 8, 16)
        val reply = transact(COMMAND_CLOSE, body, treeId)
        if (reply.status != STATUS_SUCCESS && reply.status !in NOT_FOUND &&
            reply.status != STATUS_FILE_CLOSED && reply.status != STATUS_INVALID_HANDLE
        ) {
            expectSuccess(reply)
        }
    }

    /** @return 是否完整枚举完（没被叫停） */
    private fun queryDirectory(fileId: ByteArray, visitor: (Entry) -> Boolean): Boolean {
        val pattern = "*".toByteArray(Charsets.UTF_16LE)
        var restart = true
        while (true) {
            val body = ByteArray(32 + pattern.size)
            Le.p16(body, 0, 33)
            body[2] = FILE_DIRECTORY_INFORMATION.toByte()
            if (restart) body[3] = SMB2_RESTART_SCANS.toByte() // 只有第一包能重置枚举位置，否则会从头来回到死循环
            restart = false
            System.arraycopy(fileId, 0, body, 8, 16)
            Le.p16(body, 24, 96) // FileNameOffset = 64 + 32
            Le.p16(body, 26, pattern.size)
            Le.p32(body, 28, DIRECTORY_BUFFER.toLong())
            System.arraycopy(pattern, 0, body, 32, pattern.size)
            val reply = transact(COMMAND_QUERY_DIRECTORY, body, treeId)
            if (reply.status == STATUS_NO_MORE_FILES || reply.status == STATUS_NO_SUCH_FILE) return true
            expectSuccess(reply)
            if (reply.body.size < 8) return true
            val start = Le.u16(reply.body, 2) - 64
            val length = Le.u32(reply.body, 4).toInt()
            if (length <= 0 || start < 0 || start + length > reply.body.size) return true
            var position = start
            var complete = true
            while (true) {
                val next = Le.u32(reply.body, position).toInt()
                val nameLength = Le.u32(reply.body, position + 60).toInt()
                val attributes = Le.u32(reply.body, position + 56)
                val size = Le.u64(reply.body, position + 40)
                val nameEnd = position + 64 + nameLength
                val name = if (nameLength in 0..2048 && nameEnd <= start + length) {
                    String(reply.body, position + 64, nameLength, Charsets.UTF_16LE)
                } else {
                    ""
                }
                if (name.isNotEmpty() && name != "." && name != "..") {
                    if (!visitor(Entry(name, attributes and FILE_ATTRIBUTE_DIRECTORY != 0L, size))) {
                        complete = false
                        break
                    }
                }
                if (next <= 0 || position + next >= start + length) break
                position += next
            }
            if (!complete) return false
        }
    }

    private fun readChunk(id: ByteArray, generation: Int, offset: Long, length: Int): ByteArray = withSession {
        if (generation != sessionGeneration) {
            throw SmbException("连接刚重建过，文件句柄已失效，请重新打开", STATUS_FILE_CLOSED)
        }
        val body = ByteArray(48)
        Le.p16(body, 0, 49)
        Le.p32(body, 4, length.toLong())
        Le.p64(body, 8, offset)
        System.arraycopy(id, 0, body, 16, 16)
        val reply = transact(COMMAND_READ, body, treeId)
        if (reply.status == STATUS_END_OF_FILE) return@withSession ByteArray(0)
        expectSuccess(reply)
        val start = (reply.body[2].toInt() and 0xFF) - 64
        val count = Le.u32(reply.body, 4).toInt()
        if (count <= 0 || start < 0 || start + count > reply.body.size) ByteArray(0) else reply.body.copyOfRange(start, start + count)
    }

    // ── 报文收发 ───────────────────────────────────────────────────────────

    /**
     * 发一个请求、收一个应答。有签名器就签请求、验应答。
     * 所有 I/O 都在这把锁后面串行；任何 I/O 异常都把连接标记为失效，下一次调用会自动重连。
     */
    private fun transact(command: Int, body: ByteArray, tree: Long): Reply = synchronized(lock) {
        val packet = ByteArray(64 + body.size)
        Le.p32(packet, 0, PROTOCOL_ID)
        Le.p16(packet, 4, 64)
        Le.p16(packet, 6, 1) // CreditCharge：一次最多读 63KB，占一个信用
        Le.p16(packet, 12, command)
        Le.p16(packet, 14, 1) // CreditsRequested
        Le.p64(packet, 24, messageId++)
        Le.p32(packet, 36, tree)
        Le.p64(packet, 40, sessionId)
        System.arraycopy(body, 0, packet, 64, body.size)
        val currentSigner = signer
        if (currentSigner != null) {
            // 标志位在头部里、属于被签名的内容：必须先置「已签名」再算签名
            Le.p32(packet, 16, Le.u32(packet, 16) or SMB2_FLAGS_SIGNED)
            System.arraycopy(currentSigner.compute(packet), 0, packet, 48, 16)
        }

        val reply = try {
            exchange(packet)
        } catch (error: IOException) {
            dropConnection()
            throw error
        }
        // 第一条登录请求发出时还没有密钥，它之前的应答没法验；之后只要有签名器，带签名的应答必须对得上。
        if (currentSigner != null) {
            // 登录被拒的应答验不了：口令不对就推不出服务器那把密钥（它照样会给拒绝应答签名），直接把状态报给用户
            val verifiable = command != COMMAND_SESSION_SETUP || reply.status == STATUS_SUCCESS
            if (reply.flags and SMB2_FLAGS_SIGNED != 0L) {
                if (verifiable && !SmbCrypto.constantTimeEquals(currentSigner.compute(reply.raw), reply.raw.copyOfRange(48, 64))) {
                    dropConnection()
                    throw SmbException("SMB 应答签名不匹配（服务器不兼容或连接被劫持）", reply.status)
                }
            } else if (signingRequired && reply.status == STATUS_SUCCESS && command != COMMAND_SESSION_SETUP) {
                // 带错误状态的应答不签名是正常的（登录被拒就是），让下面的状态检查去报真正的原因；
                // 登录成功那条应答也放行 —— 会话的签名状态是它之后才确立的（impacket 就不签这一条）
                dropConnection()
                throw SmbException("服务器要求签名却没有给应答签名，已断开", reply.status)
            }
        }
        reply
    }

    private fun exchange(packet: ByteArray): Reply {
        // NetBIOS 会话头：1 字节类型 + 3 字节长度（请求最长 120 字节出头，高字节恒为 0）
        val frame = ByteArray(packet.size + 4)
        frame[2] = (packet.size ushr 8).toByte()
        frame[3] = packet.size.toByte()
        System.arraycopy(packet, 0, frame, 4, packet.size)
        val out = output ?: throw IOException("SMB 未连接")
        out.write(frame)
        out.flush()

        val source = input ?: throw IOException("SMB 未连接")
        val header = ByteArray(4)
        readFully(source, header)
        if (header[0].toInt() != 0) throw SmbException("SMB 会话消息类型异常（${header[0]}）")
        val length = ((header[1].toInt() and 0xFF) shl 16) or ((header[2].toInt() and 0xFF) shl 8) or (header[3].toInt() and 0xFF)
        val raw = ByteArray(length)
        readFully(source, raw)
        if (length >= 4 && raw[0] == 0xFF.toByte()) throw SmbException("该服务器只支持 SMB1，电视端无法连接")
        if (length < 64 || Le.u32(raw, 0) != PROTOCOL_ID) throw SmbException("SMB 响应无法识别")
        // 头部：状态 8、标志 16、TreeId 36、SessionId 40、签名 48、正文从 64 开始
        return Reply(Le.u32(raw, 8), Le.u32(raw, 16), Le.u64(raw, 40), Le.u32(raw, 36), raw.copyOfRange(64, length), raw)
    }

    private fun readFully(source: BufferedInputStream, buffer: ByteArray) {
        var read = 0
        while (read < buffer.size) {
            val count = source.read(buffer, read, buffer.size - read)
            if (count < 0) throw IOException("SMB 连接已断开")
            read += count
        }
    }

    private fun expectSuccess(reply: Reply) {
        if (reply.status != STATUS_SUCCESS) throw SmbException(describeStatus(reply.status), reply.status)
    }

    private fun securityBuffer(reply: Reply): ByteArray {
        if (reply.body.size < 8) return ByteArray(0)
        val start = Le.u16(reply.body, 4) - 64
        val length = Le.u16(reply.body, 6)
        return if (length == 0 || start < 0 || start + length > reply.body.size) {
            ByteArray(0)
        } else {
            reply.body.copyOfRange(start, start + length)
        }
    }

    private fun disconnectBody() = ByteArray(4).also { Le.p16(it, 0, 4) }

    private inline fun <T> withSession(block: () -> T): T = synchronized(lock) {
        connect()
        block()
    }

    companion object {
        const val DEFAULT_PORT = 445
        private const val CONNECT_TIMEOUT_MS = 5_000
        private const val READ_TIMEOUT_MS = 20_000

        private const val PROTOCOL_ID = 0x424D53FEL // FE 'S' 'M' 'B'
        private const val COMMAND_NEGOTIATE = 0x0000
        private const val COMMAND_SESSION_SETUP = 0x0001
        private const val COMMAND_LOGOFF = 0x0002
        private const val COMMAND_TREE_CONNECT = 0x0003
        private const val COMMAND_TREE_DISCONNECT = 0x0004
        private const val COMMAND_CREATE = 0x0005
        private const val COMMAND_CLOSE = 0x0006
        private const val COMMAND_READ = 0x0008
        private const val COMMAND_QUERY_DIRECTORY = 0x000E

        private const val DIALECT_002 = 0x0202
        private const val DIALECT_21 = 0x0210
        private const val DIALECT_30 = 0x0300
        private const val DIALECT_302 = 0x0302

        private const val SMB2_NEGOTIATE_SIGNING_ENABLED = 1
        private const val SMB2_NEGOTIATE_SIGNING_REQUIRED = 2
        private const val SMB2_RESTART_SCANS = 1
        private const val SMB2_FLAGS_SIGNED = 8L // 0x04 是 SMB2_FLAGS_RELATED_OPERATIONS，别弄混
        private const val SMB2_SESSION_FLAG_IS_GUEST = 1
        private const val SMB2_SESSION_FLAG_IS_NULL = 2
        private const val SMB2_SESSION_FLAG_ENCRYPT_DATA = 4
        private const val SMB2_SHARE_TYPE_DISK = 1
        private const val SMB2_IMPERSONATION_IMPERSONATION = 2L

        private const val STATUS_SUCCESS = 0L
        private const val STATUS_MORE_PROCESSING_REQUIRED = 0xC0000016L
        private const val STATUS_END_OF_FILE = 0xC0000011L
        private const val STATUS_NO_MORE_FILES = 0x80000006L
        private const val STATUS_INVALID_HANDLE = 0xC0000008L
        private const val STATUS_NO_SUCH_FILE = 0xC000000FL
        private const val STATUS_FILE_CLOSED = 0xC0000120L
        private const val STATUS_OBJECT_NAME_INVALID = 0xC0000033L
        private const val STATUS_OBJECT_NAME_NOT_FOUND = 0xC0000034L
        private const val STATUS_OBJECT_PATH_NOT_FOUND = 0xC000003AL
        private const val STATUS_DELETE_PENDING = 0xC0000056L
        private const val STATUS_FILE_IS_A_DIRECTORY = 0xC00000BAL
        private const val STATUS_NOT_A_DIRECTORY = 0xC0000100L

        /** 「没有这个东西」的几种说法：打开 / 关闭句柄时都按不存在处理。 */
        private val NOT_FOUND = longArrayOf(
            STATUS_OBJECT_NAME_NOT_FOUND, STATUS_OBJECT_PATH_NOT_FOUND, STATUS_NO_SUCH_FILE,
            STATUS_OBJECT_NAME_INVALID, STATUS_DELETE_PENDING,
        )

        private const val FILE_READ_DATA = 0x1L
        private const val FILE_READ_ATTRIBUTES = 0x80L
        private const val SYNCHRONIZE = 0x100000L
        private const val FILE_ATTRIBUTE_NORMAL = 0x80L
        private const val FILE_ATTRIBUTE_DIRECTORY = 0x10L
        private const val FILE_SHARE_READ = 0x1L
        private const val FILE_SHARE_WRITE = 0x2L
        private const val FILE_SHARE_DELETE = 0x4L
        private const val FILE_OPEN = 1L
        private const val FILE_DIRECTORY_FILE = 0x1L
        private const val FILE_SYNCHRONOUS_IO_NONALERT = 0x10L
        // FileDirectoryInformation：最简单的枚举类别（所有服务器都必须支持）。
        // 不用带 FileId 的类别 37：impacket 把 37 / 38 两个常量写反了，按它自己的理解回包，布局与规范对不上。
        private const val FILE_DIRECTORY_INFORMATION = 1

        /** 每次最多读这么多：保持 CreditCharge = 1，也避免大响应占内存。 */
        private const val READ_CHUNK = 63 * 1024
        private const val DIRECTORY_BUFFER = 32 * 1024

        /** 把界面用的 `/a/b` 换成 SMB 的 `a\b`；空串表示共享根目录。 */
        internal fun toSmbPath(path: String): ByteArray =
            path.trim().trim('/').replace('/', '\\').toByteArray(Charsets.UTF_16LE)

        /** 把 NT 状态码翻译成给用户看的一句话。 */
        @JvmStatic
        fun describeStatus(status: Long): String = when (status) {
            STATUS_MORE_PROCESSING_REQUIRED -> "服务器在登录阶段返回了意外的状态"
            0xC000006AL, 0xC0000064L, 0xC000006DL -> "登录失败：用户名或密码不对"
            0xC0000072L, 0xC0000234L, 0xC000006EL, 0xC0000238L -> "该账号已被禁用或锁定"
            0xC0000022L -> "没有权限访问该共享"
            0xC00000CCL, 0xC00000C4L -> "服务器上没有这个共享"
            STATUS_OBJECT_NAME_NOT_FOUND -> "共享里的文件不存在"
            STATUS_OBJECT_PATH_NOT_FOUND, STATUS_NO_SUCH_FILE -> "共享里的路径不存在"
            STATUS_FILE_CLOSED, STATUS_INVALID_HANDLE -> "文件句柄已失效，请重试"
            0xC0000203L, 0xC000020CL, 0xC0000121L, 0xC00000C9L -> "登录会话已失效，请重新连接"
            else -> "服务器返回错误 0x%08X".format(status and 0xFFFFFFFFL)
        }
    }
}

/** 小端整数的读写。 */
internal object Le {
    fun u16(b: ByteArray, o: Int): Int = (b[o].toInt() and 0xFF) or ((b[o + 1].toInt() and 0xFF) shl 8)
    fun u32(b: ByteArray, o: Int): Long = u16(b, o).toLong() or (u16(b, o + 2).toLong() shl 16)
    fun u64(b: ByteArray, o: Int): Long = u32(b, o) or (u32(b, o + 4) shl 32)
    fun p16(b: ByteArray, o: Int, v: Int) {
        b[o] = v.toByte()
        b[o + 1] = (v shr 8).toByte()
    }
    fun p32(b: ByteArray, o: Int, v: Long) {
        p16(b, o, (v and 0xFFFF).toInt())
        p16(b, o + 2, ((v shr 16) and 0xFFFF).toInt())
    }
    fun p64(b: ByteArray, o: Int, v: Long) {
        p32(b, o, v and 0xFFFFFFFFL)
        p32(b, o + 4, v ushr 32)
    }
}
