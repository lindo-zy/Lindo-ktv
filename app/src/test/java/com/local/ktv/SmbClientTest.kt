package com.local.ktv

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.InputStream

/**
 * 内建 SMB 客户端对着测试服务器（`app/src/test/smb/smb_test_server.py`，基于 impacket）跑完整的登录 / 列目录 / 读文件。
 *
 * 默认跳过。本地联调时先按该脚本的三种模式各起一个服务器，再把地址传进来：
 * ```
 * repo $ ./gradlew :app:testDebugUnitTest -Dktv.smb.test=127.0.0.1 \
 *          [-Dktv.smb.logs=<服务器日志目录>] --tests "com.local.ktv.SmbClientTest"
 * ```
 *
 * 共享目录由 `smb_fixture.py` 生成（内容是确定性的，测试里用同一套算法重算后比对）：
 *
 * | 端口 | 模式 | 账号 |
 * |---|---|---|
 * | 14450 | SMB 3.0.2，强制签名（AES-CMAC） | ktv / secret123 |
 * | 14451 | SMB 2.1，强制签名（HMAC-SHA256） | ktv / secret123 |
 * | 14452 | SMB 2.1，不强制签名 | 来宾（不填账号） |
 * | 14453 | SMB 2.1，不强制签名 | ktv / secret123 |
 * | 14454 | SMB 2.0.2，不强制签名 | ktv / secret123 |
 *
 * 两种签名模式下服务器会用 impacket 自己的实现校验电视端发出的**每个**请求的签名，
 * 签名错一个包就会被断开 —— 所以这些用例通过，等于签名被另一套独立实现认可了。
 */
class SmbClientTest {
    private fun assumeHost(): String {
        val host = System.getProperty("ktv.smb.test")?.takeIf(String::isNotBlank)
        assumeTrue("set -Dktv.smb.test=<host> to run against app/src/test/smb/smb_test_server.py", host != null)
        return host!!
    }

    @Test
    fun smb302WithRequiredSigningAesCmac() = suite(port = 14450, dialect = 0x0302, signingRequired = true, log = "smb_signing3.log")

    @Test
    fun smb21WithRequiredSigningHmacSha256() = suite(port = 14451, dialect = 0x0210, signingRequired = true, log = "smb_signing21.log")

    @Test
    fun smb21PlainWithAccountStillSigns() = suite(port = 14453, dialect = 0x0210, signingRequired = false)

    @Test
    fun smb202Dialect() = suite(port = 14454, dialect = 0x0202, signingRequired = false)

    @Test
    fun guestShareWithoutCredentials() = suite(port = 14452, dialect = 0x0210, signingRequired = false, user = "", password = "")

    @Test
    fun wrongPasswordIsReportedInPlainWords() {
        val host = assumeHost()
        val client = SmbClient(host, "SONGS", "ktv", "wrong-password", port = 14453)
        try {
            client.connect()
            fail("should fail")
        } catch (expected: SmbClient.SmbException) {
            assertTrue(expected.message!!, expected.message!!.contains("用户名或密码不对"))
        }
    }

    @Test
    fun missingShareIsReported() {
        val host = assumeHost()
        val client = SmbClient(host, "NO_SUCH_SHARE", "ktv", "secret123", port = 14453)
        try {
            client.connect()
            fail("should fail")
        } catch (expected: SmbClient.SmbException) {
            println("missing share -> ${expected.message}")
            assertTrue(expected.message!!, expected.message!!.contains("共享"))
        } finally {
            client.close()
        }
    }

    @Test
    fun nothingIsListeningOnThatPort() {
        val client = SmbClient("127.0.0.1", "SONGS", "", "", port = 14499, connectTimeoutMs = 1500)
        try {
            client.connect()
            fail("should fail")
        } catch (expected: SmbClient.SmbException) {
            assertTrue(expected.message!!, expected.message!!.contains("连不上"))
        }
    }

    private fun suite(port: Int, dialect: Int, signingRequired: Boolean, user: String = "ktv", password: String = "secret123", log: String? = null) {
        val host = assumeHost()
        val client = SmbClient(host, "SONGS", user, password, port = port)
        try {
            client.connect()
            assertTrue(client.isConnected)
            assertEquals("dialect", dialect, client.dialect())
            assertEquals("signingRequired", signingRequired, client.isSigningRequired())

            // 共享根目录：文件 / 目录 / 中文名
            val root = client.list("")
            assertEquals(
                setOf("1000001.ts", "2000002.mp3", "big.ts", "empty", "hello.ts", "ktv", "many", "notes.txt", "sub", "周杰伦"),
                root.map { it.name }.toSet(),
            )
            assertEquals(setOf("empty", "ktv", "many", "sub", "周杰伦"), root.filter { it.isDirectory }.map { it.name }.toSet())
            assertEquals(76_800L, root.first { it.name == "hello.ts" }.size)
            assertEquals(1_500_003L, root.first { it.name == "big.ts" }.size)
            assertTrue(client.list("empty").isEmpty())

            // 大目录分页：700 个文件（一个 32KB 应答装不下，要好几次续查）
            val many = client.list("/many/")
            assertEquals(700, many.size)
            assertEquals("f000000.ts", many[0].name)
            assertEquals("f000699.ts", many[699].name)
            for (entry in many) {
                val index = entry.name.removePrefix("f").removeSuffix(".ts").toInt()
                assertEquals((16 + index % 7).toLong(), entry.size)
            }
            var seen = 0
            assertFalse(client.scan("many") { seen++; seen < 100 })
            assertEquals(100, seen)
            var all = 0
            assertTrue(client.scan("/many") { all++; true })
            assertEquals(700, all)

            // 整文件读（别扭的缓冲大小，逼出跨包拼接；每次 read 是一个 SMB 往返，所以小缓冲只用在小文件上）
            assertArrayEquals(pattern(5_000, 0x0BADF00D), client.open("sub/nested.ts").use { readAll(it, 7) })
            assertArrayEquals(pattern(76_800, 0x12345678), client.open("hello.ts").use { readAll(it, 1000) })
            assertArrayEquals(pattern(40_977, 0x51ED270B), client.open("/周杰伦/稻香.ts").use { readAll(it, 64 * 1024 + 1) })
            assertArrayEquals(pattern(1_500_003, 0x9E3779B9.toInt()), client.open("/big.ts").use { readAll(it, 63 * 1024) })

            // 随机访问：拖动进度条就是 seek + read
            client.open("big.ts").use { file ->
                assertEquals(1_500_003L, file.size)
                val big = pattern(1_500_003, 0x9E3779B9.toInt())
                file.seek(1_000_000)
                val buffer = ByteArray(10_000)
                assertEquals(10_000, file.read(buffer, 0, buffer.size))
                assertArrayEquals(big.copyOfRange(1_000_000, 1_010_000), buffer)
                file.seek(1_499_000)
                val tail = readAll(file, 333)
                assertArrayEquals(big.copyOfRange(1_499_000, big.size), tail)
                assertEquals(-1, file.read(buffer, 0, buffer.size))
                file.seek(0)
                assertEquals(big[0], file.read().toByte())
                assertEquals(1, file.position())
            }

            // stat / exists / fileSize
            assertTrue(client.stat("sub")!!.isDirectory)
            assertFalse(client.stat("hello.ts")!!.isDirectory)
            assertEquals(5_000L, client.stat("sub/nested.ts")!!.size)
            assertNull(client.stat("nope"))
            assertNull(client.stat("hello.ts/nope"))
            assertTrue(client.exists("hello.ts"))
            assertFalse(client.exists("nope.ts"))
            assertEquals(12L, client.fileSize("notes.txt"))
            assertNull("目录不是文件", client.fileSize("sub"))

            // 不存在的东西：报的是给人看的一句话
            assertSmbError(client, "文件不存在") { client.open("nope.ts") }
            assertSmbError(client, "路径不存在") { client.list("nope") }
            assertSmbError(client, "文件不存在") { client.open("sub") }

            // 关掉之后再调用会自动重连
            client.close()
            assertFalse(client.isConnected)
            assertEquals(76_800L, client.fileSize("hello.ts"))
            assertTrue(client.isConnected)

            // 两个线程同时读：请求在锁后面排队，内容不能串
            val first = Thread { assertArrayEquals(pattern(76_800, 0x12345678), client.open("hello.ts").use { readAll(it, 4096) }) }
            val second = Thread { assertArrayEquals(pattern(1_500_003, 0x9E3779B9.toInt()), client.open("big.ts").use { readAll(it, 32 * 1024) }) }
            first.start()
            second.start()
            first.join(60_000)
            second.join(60_000)
            assertFalse("threads hung", first.isAlive || second.isAlive)

            log?.let { assertSignatureLogVerified(it) }
        } finally {
            client.close()
        }
    }

    /** 签名模式下，测试服务器每验过一个请求就记一行；这里确认它确实验过、而且没有一次不对。 */
    private fun assertSignatureLogVerified(name: String) {
        val dir = System.getProperty("ktv.smb.logs") ?: return
        val text = File(dir, name).readText(Charsets.UTF_8)
        assertFalse("server rejected a signature:\n$text", text.contains("BAD SIGNATURE"))
        for (command in listOf(3, 4, 5, 6, 8, 14)) { // TREE_CONNECT / TREE_DISCONNECT / CREATE / CLOSE / READ / QUERY_DIRECTORY
            assertTrue("no verified request for command=$command in $name", text.contains("SIGNATURE OK command=$command "))
        }
        val total = Regex("SIGNATURE OK command=\\d+ total=(\\d+)").findAll(text).maxOfOrNull { it.groupValues[1].toInt() } ?: 0
        println("$name: $total verified requests")
        assertTrue(total > 700)
    }

    private fun assertSmbError(client: SmbClient, fragment: String, block: () -> Unit) {
        try {
            block()
            fail("should fail")
        } catch (expected: SmbClient.SmbException) {
            assertTrue(expected.message!!, expected.message!!.contains(fragment))
        }
    }

    /** 从当前位置读到文件末尾（不关流；调用方用 use { } 关）。 */
    private fun readAll(stream: InputStream, bufferSize: Int): ByteArray {
        val out = ByteArrayOutputStream()
        val buffer = ByteArray(bufferSize)
        while (true) {
            val count = stream.read(buffer, 0, buffer.size)
            if (count < 0) break
            out.write(buffer, 0, count)
        }
        return out.toByteArray()
    }

    /** 与 `smb_fixture.py` 相同的确定性内容：`state = state * 1103515245 + 12345`，小端 4 字节一块。 */
    private fun pattern(size: Int, seed: Int): ByteArray {
        val out = ByteArray((size + 3) / 4 * 4)
        var state = seed
        for (offset in out.indices step 4) {
            state = state * 1103515245 + 12345
            Le.p32(out, offset, state.toLong())
        }
        return out.copyOf(size)
    }

    @Suppress("unused")
    private fun describe(error: IOException): String = error.message ?: error.javaClass.simpleName
}
