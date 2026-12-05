#!/usr/bin/env python3
"""麦动 KTV 局域网点歌服务：电脑端提供曲库查询与歌曲下载，电视端只做展示与播放。

用法：python lan_server.py [--db muse.db] [--songs DIR] [--port 8787] [--no-strict-url]
Windows 下也可以直接双击 start.bat。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lan_server.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
