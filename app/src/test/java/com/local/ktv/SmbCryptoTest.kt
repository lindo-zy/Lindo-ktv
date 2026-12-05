package com.local.ktv

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.charset.StandardCharsets
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * SMB 用到的加密原语的标准向量。
 *
 * MD4 / AES-CMAC 用 RFC 1320 / RFC 4493 的官方向量；NTLMv2 与 SMB 签名向量是用 impacket
 * （另一套独立实现）预先算出来的固定值。标准向量本身也都拿第三方实现复核过。
 */
class SmbCryptoTest {
    private fun hex(text: String): ByteArray =
        ByteArray(text.length / 2) { ((Character.digit(text[it * 2], 16) shl 4) + Character.digit(text[it * 2 + 1], 16)).toByte() }

    private fun ByteArray.hex(): String = joinToString("") { "%02x".format(it.toInt() and 0xFF) }

    private fun le64(value: Long): ByteArray = ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN).putLong(value).array()

    private fun le32(value: Long): ByteArray = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(value.toInt()).array()

    @Test
    fun md4MatchesRfc1320AndPaddingBoundaries() {
        val vectors = listOf(
            "" to "31d6cfe0d16ae931b73c59d7e0c089c0",
            "a" to "bde52cb31de33e46245e05fbdbd6fb24",
            "abc" to "a448017aaf21d8525fc10ae87aa6729d",
            "message digest" to "d9130a8164549fe818874806e1c7014b",
            "abcdefghijklmnopqrstuvwxyz" to "d79e1c308aa5bbcdeea8ed63df412da9",
            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789" to "043f8582f241db351ce627e153e7f0e4",
            "1234567890".repeat(8) to "e33b4ddc9c38f2199c3e7b164fcc0536",
            // 下面三个专治「补位长度」写错：55 / 56 / 64 字节时分块数不同
            "x".repeat(55) to "92f32bb82c95ad10e8f87ae58ab06807",
            "x".repeat(56) to "374d5f08103b7092c83b4626ebceffab",
            "x".repeat(64) to "b1abf956a5ae6f3221e5fe85e300fbb0",
        )
        for ((text, expected) in vectors) {
            assertEquals(text.take(12), expected, SmbCrypto.md4(text.toByteArray(StandardCharsets.US_ASCII)).hex())
        }
    }

    @Test
    fun ntHashOfWellKnownPasswords() {
        // NT 散列 = MD4(口令的 UTF-16LE)；这两组是业内通用的对照值
        assertEquals("a4f49c406510bdcab6824ee7c30fd852", SmbCrypto.md4("Password".toByteArray(Charsets.UTF_16LE)).hex())
        assertEquals("8846f7eaee8fb117ad06bdd830b7586c", SmbCrypto.md4("password".toByteArray(Charsets.UTF_16LE)).hex())
        assertEquals("31d6cfe0d16ae931b73c59d7e0c089c0", SmbCrypto.md4("".toByteArray(Charsets.UTF_16LE)).hex())
    }

    @Test
    fun aesCmacMatchesRfc4493() {
        val key = hex("2b7e151628aed2a6abf7158809cf4f3c")
        val aes = Cipher.getInstance("AES/ECB/NoPadding")
        val vectors = listOf(
            "" to "bb1d6929e95937287fa37d129b756746",
            "6bc1bee22e409f96e93d7e117393172a" to "070a16b46b4d4144f79bdd9dd04a287c",
            "6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411" to
                "dfa66747de9ae63030ca32611497c827",
            "6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411" +
                "e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710" to "51f0bebf7e3b9d92fc49741779363cfe",
        )
        for ((message, expected) in vectors) {
            assertEquals("len=${message.length / 2}", expected, SmbCrypto.aesCmac(aes, key, hex(message)).hex())
        }
    }

    @Test
    fun smb3SigningKeyAndSignaturesMatchImpacket() {
        val key = ByteArray(16) { (0x30 + it).toByte() }
        // SigningKey = KDF(SessionKey, "SMB2AESCMAC\0", "SmbSign\0", 128)
        assertEquals("183f3f481d331b7e8c4e54be58be6185", SmbCrypto.signingKey(0x0302, key).hex())
        // 2.x 不派生，直接用会话密钥
        assertArrayEquals(key, SmbCrypto.signingKey(0x0210, key))

        // 一条 READ 请求（64 字节头 + 48 字节正文），签名位置清零
        val header = ByteBuffer.allocate(64).order(ByteOrder.LITTLE_ENDIAN)
            .put(byteArrayOf(0xFE.toByte(), 'S'.code.toByte(), 'M'.code.toByte(), 'B'.code.toByte()))
            .putShort(64)
            .putShort(1)
            .putInt(0)
            .putShort(8)
            .putShort(1)
            .putInt(4)
            .putInt(0)
            .putLong(5)
            .putInt(1)
            .putInt(0x100)
            .putLong(-8613303245919276254L) // 0x8877665544433322，超出 Long 字面量范围，按补码写
            .put(ByteArray(16))
            .array()
        val body = ByteBuffer.allocate(48).order(ByteOrder.LITTLE_ENDIAN)
            .putShort(49)
            .put(0.toByte())
            .put(0.toByte())
            .putInt(0xF000)
            .putLong(0x1234567890L)
            .put(ByteArray(16) { (0x20 + it).toByte() })
            .putInt(0)
            .putInt(0)
            .putInt(0)
            .putShort(0)
            .putShort(0)
            .array()
        val packet = header + body
        assertEquals(112, packet.size)
        assertEquals("packet=${packet.hex()}", "065818083e273b1c49af48a84107f944", SmbCrypto.Signer(0x0210, key).compute(packet).hex())
        assertEquals("3251b769f3be4f502255425bab175157", SmbCrypto.Signer(0x0302, key).compute(packet).hex())
        // 2.0.2 / 3.0 也是这两套
        assertEquals("065818083e273b1c49af48a84107f944", SmbCrypto.Signer(0x0202, key).compute(packet).hex())
        assertEquals("3251b769f3be4f502255425bab175157", SmbCrypto.Signer(0x0300, key).compute(packet).hex())
    }

    @Test
    fun kdfCounterModeConcatenatesBlocks() {
        val key = ByteArray(16) { (0x30 + it).toByte() }
        val label = "SMB2AESCMAC\u0000".toByteArray(StandardCharsets.US_ASCII)
        val context = "SmbSign\u0000".toByteArray(StandardCharsets.US_ASCII)
        val short = SmbCrypto.kdfCounterMode(key, label, context, 128)
        val long = SmbCrypto.kdfCounterMode(key, label, context, 384)
        assertEquals(16, short.size)
        assertEquals(48, long.size)
        // 输出 = HMAC-SHA256(K, BE32(i) | Label | 0x00 | Context | BE32(L)) 逐块拼接后截断到 L 位
        fun be32(value: Int): ByteArray = ByteBuffer.allocate(4).order(ByteOrder.BIG_ENDIAN).putInt(value).array()
        fun block(counter: Int, bits: Int): ByteArray {
            val mac = Mac.getInstance("HmacSHA256").apply { init(SecretKeySpec(key, "HmacSHA256")) }
            mac.update(be32(counter))
            mac.update(label)
            mac.update(0.toByte())
            mac.update(context)
            mac.update(be32(bits))
            return mac.doFinal()
        }
        assertArrayEquals(block(1, 128).copyOf(16), short)
        // 384 位 = 第一块完整的 32 字节 + 第二块的前 16 字节
        assertArrayEquals(block(1, 384) + block(2, 384).copyOf(16), long)
    }

    @Test
    fun ntlmv2ResponsesMatchImpacket() {
        val clientChallenge = hex("0011223344556677")
        val fixedRandom = object : SecureRandom() {
            override fun nextBytes(bytes: ByteArray) {
                assertEquals(8, bytes.size)
                System.arraycopy(clientChallenge, 0, bytes, 0, 8)
            }
        }
        // 让 FILETIME 恰好是 130000000000000000
        val now = { 130000000000000000L / 10_000L - 11644473600000L }
        val challenge = challengeMessage(hex("0123456789abcdef"), "", ByteArray(0))
        val auth = NtlmAuth("user", "Password", "Domain", workstation = "KTV", random = fixedRandom, nowMillis = now)
        val type3 = auth.authenticate(challenge)

        fun field(offset: Int): ByteArray {
            val length = Le.u16(type3, offset)
            val start = Le.u32(type3, offset + 4).toInt()
            return type3.copyOfRange(start, start + length)
        }
        assertEquals("NTLMSSP\u0000", String(type3, 0, 8, Charsets.ISO_8859_1))
        assertEquals(3L, Le.u32(type3, 8))
        // LMv2 = HMAC-MD5(ResponseKeyNT, ServerChallenge + ClientChallenge) + ClientChallenge
        assertEquals("cf348aaf3bd48479f42c314e377c40cf0011223344556677", field(12).hex())
        // 负载顺序：域(12) 用户(8) 工作站(6) LM(24) NT；描述符里的偏移必须与之相符
        assertEquals(64L, Le.u32(type3, 32))
        assertEquals(76L, Le.u32(type3, 40))
        assertEquals(84L, Le.u32(type3, 48))
        assertEquals(90L, Le.u32(type3, 16))
        assertEquals(114L, Le.u32(type3, 24))
        // NTLMv2 = NTProofStr + 质询blob（4 字节版本保留 + 时间戳 + 随机数 + 4 字节保留 + 目标信息）
        val nt = field(20)
        assertEquals("5d6d1df45410a8c5beb09cb1fc62f078", nt.copyOf(16).hex())
        assertEquals(
            "01010000" + le64(130000000000000000L).hex() + "0011223344556677" + "00000000",
            nt.copyOfRange(16, nt.size).hex(),
        )
        assertEquals("Domain", String(field(28), Charsets.UTF_16LE))
        assertEquals("user", String(field(36), Charsets.UTF_16LE))
        assertEquals("KTV", String(field(44), Charsets.UTF_16LE))
        assertEquals(0, field(52).size) // EncryptedRandomSessionKey：不做密钥交换
        assertEquals(0xA0088215L, Le.u32(type3, 60))
        assertEquals(64 + 24 + nt.size + 12 + 8 + 6, type3.size) // 负载：LM + NT + 域 + 用户 + 工作站
        assertEquals("aa09062a9531286b0c1aecaf82c63b9c", auth.sessionKey.hex())
        assertTrue(auth.hasCredentials)
    }

    @Test
    fun challengeSuppliesTheDomainWhenUserLeftItBlank() {
        val targetInfo = hex("02001200" + "57004f0052004b00470052004f00550050000000" + "00000000")
        val challenge = challengeMessage(ByteArray(8) { 0x11 }, "WORKGROUP", targetInfo)
        val auth = NtlmAuth("ktv", "secret", domain = "")
        val type3 = auth.authenticate(challenge)
        fun domainOf(message: ByteArray): String {
            val length = Le.u16(message, 28)
            val start = Le.u32(message, 32).toInt()
            return String(message, start, length, Charsets.UTF_16LE)
        }
        fun ntLength(message: ByteArray) = Le.u16(message, 20)
        assertEquals("WORKGROUP", domainOf(type3))
        // 16 字节证明 + 24 字节固定头 + 目标信息
        assertEquals(16 + 24 + targetInfo.size, ntLength(type3))
        // 目标信息原样跟在 blob 末尾
        val ntStart = Le.u32(type3, 24).toInt()
        val ntLengthFull = ntLength(type3)
        assertArrayEquals(targetInfo, type3.copyOfRange(ntStart + ntLengthFull - targetInfo.size, ntStart + ntLengthFull))
        // 显式填了域就原样用
        assertEquals("HOME", domainOf(NtlmAuth("ktv", "secret", domain = "HOME").authenticate(challenge)))
    }

    @Test
    fun guestLoginUsesTheSameNtlmv2ShapeWithEmptyNames() {
        val challenge = challengeMessage(ByteArray(8) { 7 }, "WORKGROUP", ByteArray(0))
        val auth = NtlmAuth("", "", domain = "")
        val type3 = auth.authenticate(challenge)
        assertFalse(auth.hasCredentials)
        fun length(offset: Int) = Le.u16(type3, offset)
        assertEquals("WORKGROUP".length * 2, length(28)) // 域：照旧用服务器自报的
        assertEquals(0, length(36)) // 用户：空
        assertEquals(24, length(12)) // LMv2 仍然是完整的一条
        assertEquals(16 + 24, length(20))
        assertEquals(16, auth.sessionKey.size)
    }

    @Test
    fun negotiateMessageAndSpnegoWrapping() {
        val type1 = NtlmAuth("u", "p", "d").negotiate()
        assertEquals(32, type1.size)
        assertEquals("NTLMSSP\u0000", String(type1, 0, 8, Charsets.ISO_8859_1))
        assertEquals(1L, Le.u32(type1, 8))
        assertEquals(0xA0088215L, Le.u32(type1, 28))
        // 不做密钥交换
        assertEquals(0L, Le.u32(type1, 28) and 0x40000000L)

        // NegTokenInit：SEQUENCE{ [0] mechTypes{NTLMSSP}, [2] mechToken }
        val init = spnegoNegTokenInit(type1)
        // 60 40 { 06 06 SPNEGO  A0 36 { 30 34 { A0 0E { 30 0C { 06 0A NTLMSSP } }  A2 22 { 04 20 token } } } }
        assertEquals(
            "6040" + "06062b0601050502" + "a036" + "3034" + "a00e" + "300c" + "060a2b06010401823702020a" + "a222" + "0420",
            init.copyOfRange(0, 34).hex(),
        )
        assertEquals(66, init.size)
        assertArrayEquals(type1, init.copyOfRange(init.size - type1.size, init.size))
        // NegTokenResp：SEQUENCE{ [2] responseToken }
        val resp = spnegoNegTokenResp(type1)
        assertEquals("a1263024a2220420", resp.copyOfRange(0, 8).hex())
        assertEquals(40, resp.size)
        assertArrayEquals(type1, resp.copyOfRange(8, resp.size))

        val challenge = challengeMessage(ByteArray(8) { 7 }, "", ByteArray(0))
        assertArrayEquals(challenge, NtlmAuth.findChallenge(spnegoNegTokenResp(challenge)))
        assertNull(NtlmAuth.findChallenge(spnegoNegTokenInit(type1)))
        assertNull(NtlmAuth.findChallenge(ByteArray(10)))
    }

    @Test
    fun authenticateRejectsGarbage() {
        val auth = NtlmAuth("u", "p", "d")
        val garbage = listOf(ByteArray(31), ByteArray(40), "NTLMSSP\u0000".toByteArray(Charsets.ISO_8859_1) + le32(3) + ByteArray(40))
        for (message in garbage) {
            try {
                auth.authenticate(message)
                throw AssertionError("should throw")
            } catch (expected: SmbClient.SmbException) {
                assertTrue(expected.message!!.contains("无法解析"))
            }
        }
    }

    @Test
    fun constantTimeEquals() {
        val a = hex("0102030405")
        assertTrue(SmbCrypto.constantTimeEquals(a, hex("0102030405")))
        assertFalse(SmbCrypto.constantTimeEquals(a, hex("0102030406")))
        assertFalse(SmbCrypto.constantTimeEquals(a, hex("010203")))
        assertTrue(SmbCrypto.constantTimeEquals(ByteArray(0), ByteArray(0)))
    }

    companion object {
        /** 拼一条 NTLM CHALLENGE（Type2）：不带 Version，负载从第 48 字节开始。 */
        fun challengeMessage(serverChallenge: ByteArray, targetName: String, targetInfo: ByteArray): ByteArray {
            val name = targetName.toByteArray(Charsets.UTF_16LE)
            val out = ByteArrayOutputStream(64 + name.size + targetInfo.size)
            fun u16(value: Int) {
                out.write(value and 0xFF)
                out.write((value shr 8) and 0xFF)
            }
            fun u32(value: Long) {
                u16((value and 0xFFFF).toInt())
                u16(((value shr 16) and 0xFFFF).toInt())
            }
            out.write("NTLMSSP\u0000".toByteArray(Charsets.ISO_8859_1))
            u32(2)
            u16(name.size)
            u16(name.size)
            u32(48)
            u32(0xA0088215L)
            out.write(serverChallenge)
            out.write(ByteArray(8))
            u16(targetInfo.size)
            u16(targetInfo.size)
            u32((48 + name.size).toLong())
            out.write(name)
            out.write(targetInfo)
            return out.toByteArray()
        }
    }
}
