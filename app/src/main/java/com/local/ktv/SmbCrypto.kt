package com.local.ktv

import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Arrays
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * SMB 客户端用到的几个加密原语，全部只用 JDK / Android 自带的算法（AES、HmacMD5、HmacSHA256、MD5），
 * 唯一要自己写的是 MD4（NTLM 的口令散列，系统不提供）。
 */
internal object SmbCrypto {
    private const val DIALECT_30 = 0x0300

    /**
     * 一个会话的签名器：2.x 方言用 HMAC-SHA256（取前 16 字节），3.x 方言用 AES-CMAC。
     * 实例不线程安全，由 SmbClient 串行使用。
     */
    class Signer(dialect: Int, sessionKey: ByteArray) {
        private val hmac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(sessionKey, "HmacSHA256")) }
        private val aes: Cipher? = if (dialect >= DIALECT_30) Cipher.getInstance("AES/ECB/NoPadding") else null
        private val cmacKey: ByteArray? = if (dialect >= DIALECT_30) signingKey(dialect, sessionKey) else null

        /** 对「签名位置（头部第 48~64 字节）清零的整包」计算 16 字节签名（MS-SMB2 3.1.5.1）。 */
        fun compute(packet: ByteArray): ByteArray {
            val unsigned = packet.copyOf()
            Arrays.fill(unsigned, 48, 64, 0.toByte())
            val aesCipher = aes
            val key = cmacKey
            return if (aesCipher == null || key == null) hmac.doFinal(unsigned).copyOf(16) else aesCmac(aesCipher, key, unsigned)
        }
    }

    /**
     * 签名密钥：2.x 直接用 NTLM 会话密钥；3.x 再过一道 KDF
     * （MS-SMB2 3.2.5.3.1：`SigningKey = KDF(SessionKey, "SMB2AESCMAC\0", "SmbSign\0", 128)`）。
     */
    fun signingKey(dialect: Int, sessionKey: ByteArray): ByteArray =
        if (dialect < DIALECT_30) sessionKey.copyOf(16)
        else kdfCounterMode(
            sessionKey,
            "SMB2AESCMAC\u0000".toByteArray(Charsets.US_ASCII),
            "SmbSign\u0000".toByteArray(Charsets.US_ASCII),
            128,
        )

    // ── 摘要与 MAC ─────────────────────────────────────────────────────────

    fun md5(data: ByteArray): ByteArray = MessageDigest.getInstance("MD5").digest(data)

    fun hmacMd5(key: ByteArray, data: ByteArray): ByteArray =
        Mac.getInstance("HmacMD5").apply { init(SecretKeySpec(key, "HmacMD5")) }.doFinal(data)

    /**
     * MD4（RFC 1320）。只用于把口令变成 NT 散列；一次登录算一次，性能无所谓。
     * 系统出于安全考虑不提供 MD4，所以按标准实现。
     */
    fun md4(data: ByteArray): ByteArray {
        val bitLength = data.size.toLong() * 8
        val padded = ByteArray(((data.size + 8) / 64 + 1) * 64)
        System.arraycopy(data, 0, padded, 0, data.size)
        padded[data.size] = 0x80.toByte()
        Le.p64(padded, padded.size - 8, bitLength)
        var a = 0x67452301
        var b = 0xefcdab89.toInt()
        var c = 0x98badcfe.toInt()
        var d = 0x10325476
        val x = IntArray(16)
        for (offset in padded.indices step 64) {
            for (i in 0 until 16) x[i] = Le.u32(padded, offset + i * 4).toInt()
            var aa = a
            var bb = b
            var cc = c
            var dd = d
            for (i in 0 until 16) {
                when (i % 4) {
                    0 -> aa = Integer.rotateLeft(aa + ((bb and cc) or (bb.inv() and dd)) + x[i], 3)
                    1 -> dd = Integer.rotateLeft(dd + ((aa and bb) or (aa.inv() and cc)) + x[i], 7)
                    2 -> cc = Integer.rotateLeft(cc + ((dd and aa) or (dd.inv() and bb)) + x[i], 11)
                    3 -> bb = Integer.rotateLeft(bb + ((cc and dd) or (cc.inv() and aa)) + x[i], 19)
                }
            }
            for (i in 0 until 16) {
                val k = ROUND2_ORDER[i]
                when (i % 4) {
                    0 -> aa = Integer.rotateLeft(aa + ((bb and (cc or dd)) or (cc and dd)) + x[k] + 0x5A827999, 3)
                    1 -> dd = Integer.rotateLeft(dd + ((aa and (bb or cc)) or (bb and cc)) + x[k] + 0x5A827999, 5)
                    2 -> cc = Integer.rotateLeft(cc + ((dd and (aa or bb)) or (aa and bb)) + x[k] + 0x5A827999, 9)
                    3 -> bb = Integer.rotateLeft(bb + ((cc and (dd or aa)) or (dd and aa)) + x[k] + 0x5A827999, 13)
                }
            }
            for (i in 0 until 16) {
                val k = ROUND3_ORDER[i]
                when (i % 4) {
                    0 -> aa = Integer.rotateLeft(aa + (bb xor cc xor dd) + x[k] + 0x6ED9EBA1.toInt(), 3)
                    1 -> dd = Integer.rotateLeft(dd + (aa xor bb xor cc) + x[k] + 0x6ED9EBA1.toInt(), 9)
                    2 -> cc = Integer.rotateLeft(cc + (dd xor aa xor bb) + x[k] + 0x6ED9EBA1.toInt(), 11)
                    3 -> bb = Integer.rotateLeft(bb + (cc xor dd xor aa) + x[k] + 0x6ED9EBA1.toInt(), 15)
                }
            }
            a += aa
            b += bb
            c += cc
            d += dd
        }
        val out = ByteArray(16)
        Le.p32(out, 0, a.toLong())
        Le.p32(out, 4, b.toLong())
        Le.p32(out, 8, c.toLong())
        Le.p32(out, 12, d.toLong())
        return out
    }

    private val ROUND2_ORDER = intArrayOf(0, 4, 8, 12, 1, 5, 9, 13, 2, 6, 10, 14, 3, 7, 11, 15)
    private val ROUND3_ORDER = intArrayOf(0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15)

    /** AES-CMAC（RFC 4493）。[aes] 必须是 AES/ECB/NoPadding；密钥在每次调用时重新装入。 */
    fun aesCmac(aes: Cipher, key: ByteArray, data: ByteArray): ByteArray {
        aes.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"))
        fun encrypt(block: ByteArray): ByteArray = aes.doFinal(block)
        val k1 = double(encrypt(ByteArray(16)))
        val k2 = double(k1)
        val blocks = (data.size + 15) / 16
        // 最后一块完整就异或 K1；不完整（含空消息）先补位（0x80 后补零）再异或 K2
        val rest = if (blocks == 0) ByteArray(0) else data.copyOfRange((blocks - 1) * 16, data.size)
        val last = if (rest.size == 16) xor16(rest, k1) else xor16(pad(rest), k2)
        var x = ByteArray(16)
        for (i in 0 until blocks - 1) {
            x = encrypt(xor16(x, data.copyOfRange(i * 16, i * 16 + 16)))
        }
        return encrypt(xor16(last, x))
    }

    private fun double(input: ByteArray): ByteArray {
        val out = ByteArray(16)
        var carry = 0
        for (i in 15 downTo 0) {
            val value = input[i].toInt() and 0xFF
            out[i] = (((value shl 1) or carry) and 0xFF).toByte()
            carry = value shr 7
        }
        if (carry == 1) out[15] = (out[15].toInt() xor 0x87).toByte()
        return out
    }

    private fun pad(rest: ByteArray): ByteArray =
        ByteArray(16).also {
            System.arraycopy(rest, 0, it, 0, rest.size)
            it[rest.size] = 0x80.toByte()
        }

    private fun xor16(a: ByteArray, b: ByteArray): ByteArray = ByteArray(16).also { out ->
        for (i in 0 until 16) out[i] = (a[i].toInt() xor b[i].toInt()).toByte()
    }

    /**
     * NIST SP 800-108 计数器模式 KDF（PRF = HMAC-SHA256）：
     * `K(i) = HMAC-SHA256(KI, BE32(i) | Label | 0x00 | Context | BE32(L))`，取前 L 位。
     */
    fun kdfCounterMode(key: ByteArray, label: ByteArray, context: ByteArray, bits: Int): ByteArray {
        val count = maxOf(1, (bits + 255) / 256) // 每 256 位一块，向上取整
        val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(key, "HmacSHA256")) }
        val out = ByteArrayOutputStream()
        for (i in 1..count) {
            mac.update(be32(i))
            mac.update(label)
            mac.update(0.toByte())
            mac.update(context)
            mac.update(be32(bits))
            out.write(mac.doFinal())
        }
        return out.toByteArray().copyOf(bits / 8)
    }

    private fun be32(value: Int): ByteArray =
        byteArrayOf((value ushr 24).toByte(), (value ushr 16).toByte(), (value ushr 8).toByte(), value.toByte())

    /** 不因比较时间长短泄露信息的内容比较。 */
    fun constantTimeEquals(a: ByteArray, b: ByteArray): Boolean {
        if (a.size != b.size) return false
        var diff = 0
        for (i in a.indices) diff = diff or (a[i].toInt() xor b[i].toInt())
        return diff == 0
    }
}

/**
 * NTLMv2 登录（MS-NLMP）。SMB 只用到两条消息：NEGOTIATE（Type1）和 AUTHENTICATE（Type3），
 * 中间的 CHALLENGE（Type2）由服务器发来、这里解析。
 */
internal class NtlmAuth(
    private val user: String,
    private val password: String,
    /** 用户填的域 / 工作组；留空则用服务器自报的名字。 */
    private val domain: String,
    private val workstation: String = "KTV",
    private val random: SecureRandom = SecureRandom(),
    private val nowMillis: () -> Long = { System.currentTimeMillis() },
) {
    /** 登录完成后的会话密钥（16 字节），SMB 用它派生签名密钥。 */
    var sessionKey: ByteArray = ByteArray(0)
        private set

    /** 填了账号就不是来宾访问。 */
    val hasCredentials: Boolean get() = user.isNotEmpty()

    fun negotiate(): ByteArray = Bytes().apply {
        write(SIGNATURE)
        u32(1)
        // 字段描述符都是「长度 2 + 最大长度 2 + 缓冲偏移 4」；空字段指向第 32 字节（负载起点）
        u16(0)
        u16(0)
        u32(32) // DomainName：空
        u16(0)
        u16(0)
        u32(32) // Workstation：空
        u32(NEGOTIATE_FLAGS)
    }.toByteArray()

    /** 解析服务器的 CHALLENGE 并生成 AUTHENTICATE；同时算出 [sessionKey]。 */
    fun authenticate(challengeMessage: ByteArray): ByteArray {
        if (challengeMessage.size < 32 || !Arrays.equals(challengeMessage.copyOfRange(0, 8), SIGNATURE) ||
            Le.u32(challengeMessage, 8) != 2L
        ) {
            throw SmbClient.SmbException("NTLM 质询消息无法解析")
        }
        val serverChallenge = challengeMessage.copyOfRange(24, 32)
        // CHALLENGE：TargetName 在 12/16，NegotiateFlags 20，ServerChallenge 24，TargetInfo 在 40/44
        val targetName = utf16Field(challengeMessage, lengthAt = 12, offsetAt = 16)
        val infoLength = Le.u16(challengeMessage, 40)
        val infoOffset = Le.u32(challengeMessage, 44)
        val targetInfo = if (infoLength > 0 && infoOffset + infoLength <= challengeMessage.size.toLong()) {
            challengeMessage.copyOfRange(infoOffset.toInt(), infoOffset.toInt() + infoLength)
        } else {
            ByteArray(0)
        }
        // 没填域就用服务器自报的（和 Windows 客户端一样）；算散列和发出去的必须是同一个字符串
        val effectiveDomain = domain.ifEmpty { targetName }

        val clientChallenge = ByteArray(8).also { random.nextBytes(it) }
        val responseKey = SmbCrypto.hmacMd5(
            SmbCrypto.md4(password.toByteArray(Charsets.UTF_16LE)),
            user.uppercase().toByteArray(Charsets.UTF_16LE) + effectiveDomain.toByteArray(Charsets.UTF_16LE),
        )
        // NTLMv2 客户端质询（MS-NLMP 3.1.5.1.1）：版本(1) + Hi(1) + 保留(2) | 时间戳(8) | 客户端随机数(8) | 保留(4) | 目标信息
        val blob = Bytes().apply {
            write(byteArrayOf(1, 1, 0, 0))
            u64(fileTime())
            write(clientChallenge)
            u32(0)
            write(targetInfo)
        }.toByteArray()
        val proof = SmbCrypto.hmacMd5(responseKey, serverChallenge + blob)
        val ntResponse = proof + blob
        val lmResponse = SmbCrypto.hmacMd5(responseKey, serverChallenge + clientChallenge) + clientChallenge
        sessionKey = SmbCrypto.hmacMd5(responseKey, proof)

        val domainBytes = effectiveDomain.toByteArray(Charsets.UTF_16LE)
        val userBytes = user.toByteArray(Charsets.UTF_16LE)
        val hostBytes = workstation.toByteArray(Charsets.UTF_16LE)
        val out = Bytes()
        out.write(SIGNATURE)
        out.u32(3)
        // 固定部分 64 字节：签名 8 + 类型 4 + 六个 8 字节的字段描述符 + 协商标志 4（不带 Version / MIC）
        // 负载放在哪、什么顺序都可以，靠描述符里的偏移定位；这里按 impacket 的习惯排：域、用户、工作站、LM、NT
        var offset = 64
        fun place(size: Int): Int {
            val start = offset
            offset += size
            return start
        }
        val domainAt = place(domainBytes.size)
        val userAt = place(userBytes.size)
        val hostAt = place(hostBytes.size)
        val lmAt = place(lmResponse.size)
        val ntAt = place(ntResponse.size)
        place(0) // EncryptedRandomSessionKey：不做密钥交换
        fun descriptor(at: Int, size: Int) {
            out.u16(size)
            out.u16(size)
            out.u32(at.toLong())
        }
        descriptor(lmAt, lmResponse.size)
        descriptor(ntAt, ntResponse.size)
        descriptor(domainAt, domainBytes.size)
        descriptor(userAt, userBytes.size)
        descriptor(hostAt, hostBytes.size)
        descriptor(offset, 0)
        out.u32(NEGOTIATE_FLAGS)
        out.write(domainBytes)
        out.write(userBytes)
        out.write(hostBytes)
        out.write(lmResponse)
        out.write(ntResponse)
        return out.toByteArray()
    }

    private fun utf16Field(message: ByteArray, lengthAt: Int, offsetAt: Int): String {
        if (message.size < offsetAt + 4) return ""
        val length = Le.u16(message, lengthAt)
        val offset = Le.u32(message, offsetAt)
        if (length <= 0 || offset + length > message.size.toLong()) return ""
        return String(message, offset.toInt(), length, Charsets.UTF_16LE)
    }

    private fun fileTime(): Long = (nowMillis() + UNIX_TO_FILETIME_MILLIS) * 10_000

    private class Bytes : ByteArrayOutputStream(256) {
        fun u16(value: Int) {
            write(value and 0xFF)
            write((value shr 8) and 0xFF)
        }

        fun u32(value: Long) {
            u16((value and 0xFFFF).toInt())
            u16(((value shr 16) and 0xFFFF).toInt())
        }

        fun u64(value: Long) {
            u32(value and 0xFFFFFFFFL)
            u32(value ushr 32)
        }
    }

    companion object {
        private val SIGNATURE = "NTLMSSP\u0000".toByteArray(Charsets.ISO_8859_1)
        private const val UNIX_TO_FILETIME_MILLIS = 11644473600000L

        // UNICODE | REQUEST_TARGET | SIGN | NTLM | ALWAYS_SIGN | EXTENDED_SESSIONSECURITY | 128 | 56
        // 故意不带 KEY_EXCH：会话密钥直接取 NTLMv2 的，不用再解一层。
        private const val NEGOTIATE_FLAGS = 0xA0088215L

        /** 从安全 blob（可能裹着 SPNEGO）里取出 NTLM CHALLENGE；找不到返回 null。 */
        @JvmStatic
        fun findChallenge(blob: ByteArray): ByteArray? {
            for (i in 0..blob.size - 8) {
                if (blob[i] == SIGNATURE[0] && Arrays.equals(blob.copyOfRange(i, i + 8), SIGNATURE)) {
                    return if (i + 32 <= blob.size && Le.u32(blob, i + 8) == 2L) blob.copyOfRange(i, blob.size) else null
                }
            }
            return null
        }
    }
}

// ── SPNEGO 包装 ────────────────────────────────────────────────────────────
// SMB 把 NTLM 消息裹在 GSS-API 的 SPNEGO 里（RFC 4178）。只有两种固定形状，直接按 DER 拼字节。

// 1.3.6.1.5.5.2（SPNEGO）与 1.3.6.1.4.1.311.2.2.10（NTLMSSP）
private val SPNEGO_OID = byteArrayOf(0x2B, 0x06, 0x01, 0x05, 0x05, 0x02)
private val NTLMSSP_MECH_OID = byteArrayOf(0x2B, 0x06, 0x01, 0x04, 0x01, 0x82.toByte(), 0x37, 0x02, 0x02, 0x0A)

/**
 * 第一条：InitialContextToken，声明「我会 NTLMSSP」并附上 NTLM NEGOTIATE。
 * SPNEGO 用显式标签，所以是层层包裹的：
 * `60 { 06 SPNEGO, A0 { 30 { A0 { 30 { 06 NTLMSSP } } A2 { 04 token } } } }`
 */
internal fun spnegoNegTokenInit(token: ByteArray): ByteArray = der(
    0x60,
    der(0x06, SPNEGO_OID) + der(0xA0, der(0x30, der(0xA0, der(0x30, der(0x06, NTLMSSP_MECH_OID))) + der(0xA2, der(0x04, token)))),
)

/** 第二条：NegTokenResp，只带 AUTHENTICATE。 */
internal fun spnegoNegTokenResp(token: ByteArray): ByteArray =
    der(0xA1, der(0x30, der(0xA2, der(0x04, token))))

private fun der(tag: Int, content: ByteArray): ByteArray {
    val out = ByteArrayOutputStream(content.size + 4)
    out.write(tag)
    when {
        content.size < 0x80 -> out.write(content.size)
        content.size < 0x100 -> {
            out.write(0x81)
            out.write(content.size)
        }
        else -> {
            out.write(0x82)
            out.write(content.size shr 8)
            out.write(content.size and 0xFF)
        }
    }
    out.write(content)
    return out.toByteArray()
}
