"""Local-only fixture settings, kept outside the source tree."""
import os
import secrets
from pathlib import Path

root = Path(__file__).resolve().parents[1]
os.umask(0o077)
(root / '.local').mkdir(exist_ok=True)
env = root / '.env'
if not env.exists():
    with env.open('x') as f:
        print(f'POSTGRES_PASSWORD={secrets.token_hex(20)}', file=f)
        print(f'LAB_DEMO_PASSWORD={secrets.token_hex(8)}', file=f)
password = next(line.split('=',1)[1] for line in env.read_text().splitlines() if line.startswith('LAB_DEMO_PASSWORD='))
dest = root / '.local' / '联测账号.txt'
dest.write_text(f""" AI 实战训练营 | 本机联测
访问 http://127.0.0.1:8977/
测试口令    {password}

超级管理员    admin
讲师          teacher
助教          assistant（先由讲师分配作业）
主办方管理员    manager
学员          lab001 至 lab300

lab001 有三份模拟示例。lab002 可从空白开始，lab201 至 lab300 仅前两节课。
上面均为本机虚构预激活账号，共用联测口令，正式部署前必须弃用。
新导入的名单使用各自的一次性激活码，不使用联测口令。
不要将本文、.env、.local 或备份目录上传、外发或用作真实环境的数据。
""")
dest.chmod(0o600)
