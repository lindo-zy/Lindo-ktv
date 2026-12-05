"""准备 SMB 客户端单测用的共享目录（内容是确定性的，测试用同一套算法重算后比对）。

用法：python smb_fixture.py <共享目录>
"""
import os
import shutil
import sys

MASK = 0xFFFFFFFF


def content(size: int, seed: int) -> bytes:
    state = seed
    out = bytearray()
    while len(out) < size:
        state = (state * 1103515245 + 12345) & MASK
        out += state.to_bytes(4, "little")
    return bytes(out[:size])


def main() -> None:
    root = sys.argv[1]
    if os.path.isdir(root):
        shutil.rmtree(root)
    os.makedirs(os.path.join(root, "sub"))
    os.makedirs(os.path.join(root, "many"))
    os.makedirs(os.path.join(root, "empty"))
    os.makedirs(os.path.join(root, "周杰伦"))
    os.makedirs(os.path.join(root, "ktv", "sub"))
    files = {
        "hello.ts": (76_800, 0x12345678),
        "big.ts": (1_500_003, 0x9E3779B9),
        "sub/nested.ts": (5_000, 0x0BADF00D),
        "周杰伦/稻香.ts": (40_977, 0x51ED270B),
        "notes.txt": (12, 1),
        # 按曲库命名（编号.ts / 编号.mp3）的文件：SmbSongSource 扫描时只认这种
        "1000001.ts": (30_000, 101),
        "2000002.mp3": (5_000, 202),
        "ktv/1000003.ts": (12_000, 103),
        "ktv/2000004.MP3": (3_000, 104),
        "ktv/sub/1000001.ts": (7_000, 105),
    }
    for index in range(700):
        files["many/f%06d.ts" % index] = (16 + index % 7, index + 1)
    for name, (size, seed) in files.items():
        with open(os.path.join(root, name), "wb") as handle:
            handle.write(content(size, seed))
    print("files=%d root=%s" % (len(files), root))


if __name__ == "__main__":
    main()
