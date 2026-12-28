#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
新乞丐王子 Beggar Prince（世嘉 MD）简易版·魔法秒杀必中 —— 自包含构建与校验脚本

用法:
    python build_final.py <原版ROM路径> [plan.json路径] [输出目录]

不写死本机路径；只读原版 ROM，成品与 IPS 写到输出目录，长度不变。
校验: 原版 MD5 / 长度 / 白名单 / 关键靶子回读 / IPS 回打逐字节 0 差异。
"""
import hashlib
import json
import math
import os
import sys

ORIG_MD5 = 'cda1c5fa4cd72c9188a228b11150440b'
ORIG_SIZE = 4194304
EXPECTED_OUT_MD5 = 'd741d9164baf0f38cf4be4dcde26c8f3'
EXPECTED_IPS_MD5 = 'cb0502ddb1c2d6c1c4ff29792585b37a'

TYPES = {'u8': (1, 'big'), 'u16be': (2, 'big'), 'u16le': (2, 'little'),
         'u32be': (4, 'big'), 'u32le': (4, 'little')}
SAFE = {'round': round, 'int': int, 'min': min, 'max': max, 'abs': abs,
        'floor': math.floor, 'ceil': math.ceil, 'sqrt': math.sqrt, 'pow': pow}

WHITELIST = [
    (0x3D578, 0x3D58F),   # 分摊系数表 6×float
    (0x3FEE2, 0x3FFCC),   # 武器档位：攻击力 + 命中率
    (0x401FC, 0x40439),   # 魔法表：威力/学习等级/命中率/耐力（末条紧邻升级表）
    (0x4043A, 0x404E1),   # 升级表：HP/MP/经验需求
    (0xD1212, 0xD1213),   # 魔法必中点 1
    (0xD126C, 0xD126D),   # 魔法必中点 2
]


def rd(buf, off, t):
    sz, order = TYPES[t]
    return int.from_bytes(buf[off:off + sz], order)


def wr(buf, off, t, val):
    sz, order = TYPES[t]
    val &= (0xFFFFFFFF if sz == 4 else (0xFFFF if sz == 2 else 0xFF))
    buf[off:off + sz] = val.to_bytes(sz, order)


def apply_op(buf, op):
    if 'bytes' in op:
        off = int(op['bytes'], 0)
        raw = bytes.fromhex(op['hex'].replace(' ', ''))
        assert off + len(raw) <= len(buf)
        buf[off:off + len(raw)] = raw
        return
    base = int(op['base'], 0)
    stride = int(op['stride'])
    count = int(op['count'])
    t = op.get('type', 'u16be')
    sz = TYPES[t][0]
    expr = op.get('expr', 'v')
    clamp = op.get('clamp')
    monotonic = op.get('monotonic')
    grow_rate = float(op.get('grow_rate', 0.08))
    groups = op.get('group_sizes')

    old = [rd(buf, base + stride * i, t) for i in range(count)]
    vals = []
    for i, v in enumerate(old):
        ns = dict(SAFE, v=v, i=i)
        nv = int(round(eval(expr, {'__builtins__': {}}, ns)))
        if clamp:
            nv = max(int(clamp[0]), min(int(clamp[1]), nv))
        vals.append(nv)

    if monotonic:
        grow = monotonic.lower() in ('grow', 'slope', 'continue') if isinstance(monotonic, str) else bool(monotonic)
        spans = []
        if groups:
            idx = 0
            for g in groups:
                spans.append(range(idx, min(idx + g, len(vals))))
                idx += g
            if idx < len(vals):
                spans.append(range(idx, len(vals)))
        else:
            spans = [range(len(vals))]
        for sp in spans:
            for k in list(sp)[1:]:
                if vals[k] < vals[k - 1]:
                    vals[k] = vals[k - 1] + max(2, round(vals[k - 1] * grow_rate)) if grow else vals[k - 1]
            if clamp:
                for k in sp:
                    vals[k] = max(int(clamp[0]), min(int(clamp[1]), vals[k]))

    for i, nv in enumerate(vals):
        o = base + stride * i
        assert o + sz <= len(buf), '表越界 %#x' % o
        wr(buf, o, t, nv)


def build_ips(orig, patched, runs):
    payload = bytearray(b'PATCH')
    for s, e in runs:
        n = e - s + 1
        assert n <= 0xFFFF
        payload += s.to_bytes(3, 'big') + n.to_bytes(2, 'big') + patched[s:e + 1]
    payload += b'EOF'
    # 回打 IPS
    data = bytearray(orig)
    pos = 5
    recs = 0
    while pos < len(payload) - 3:
        off = int.from_bytes(payload[pos:pos + 3], 'big'); pos += 3
        sz = int.from_bytes(payload[pos:pos + 2], 'big'); pos += 2
        if sz == 0:
            rlen = int.from_bytes(payload[pos:pos + 2], 'big'); pos += 2
            val = payload[pos]; pos += 1
            data[off:off + rlen] = bytes([val]) * rlen
        else:
            data[off:off + sz] = payload[pos:pos + sz]; pos += sz
        recs += 1
    assert pos == len(payload) - 3 and payload[pos:] == b'EOF'
    assert bytes(data) == patched, 'IPS 回打不一致'
    return bytes(payload), recs


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    rom = sys.argv[1] if len(sys.argv) > 1 else os.environ.get('ROM')
    if not rom:
        print('用法: python build_final.py <原版ROM路径> [plan.json] [输出目录]')
        return 2
    plan_path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, 'plan.json')
    out_dir = sys.argv[3] if len(sys.argv) > 3 else here
    os.makedirs(out_dir, exist_ok=True)

    orig = open(rom, 'rb').read()
    assert len(orig) == ORIG_SIZE, '原版长度不符: %d' % len(orig)
    assert hashlib.md5(orig).hexdigest() == ORIG_MD5, '原版 MD5 不符（请确认是原版 ROM）'

    plan = json.load(open(plan_path, encoding='utf-8'))
    buf = bytearray(orig)
    for op in plan['ops']:
        apply_op(buf, op)
    patched = bytes(buf)
    assert len(patched) == ORIG_SIZE

    diffs = [i for i in range(ORIG_SIZE) if orig[i] != patched[i]]
    outside = [i for i in diffs if not any(s <= i <= e for s, e in WHITELIST)]
    assert not outside, '白名单外改动: %r' % outside[:10]

    runs = []
    for i in diffs:
        if runs and i == runs[-1][1] + 1:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    ips, recs = build_ips(orig, patched, runs)

    # 关键靶子回读
    assert patched[0xD1212:0xD1214] == bytes.fromhex('787f')
    assert patched[0xD126C:0xD126E] == bytes.fromhex('787f')
    assert patched[0x3D578:0x3D590] == bytes.fromhex('43640000') * 6
    assert int.from_bytes(patched[0x4043A:0x4043C], 'big') == 280
    assert int.from_bytes(patched[0x4043C:0x4043E], 'big') == 210
    assert int.from_bytes(patched[0x4043E:0x40440], 'big') == 2
    assert int.from_bytes(patched[0x3FEE2:0x3FEE4], 'big') == 120
    assert int.from_bytes(patched[0x401FC:0x401FE], 'big') == 525

    out_bin = os.path.join(out_dir, '新乞丐王子_简易版_魔法秒杀必中.bin')
    out_ips = os.path.join(out_dir, '新乞丐王子_简易版_魔法秒杀必中.ips')
    open(out_bin, 'wb').write(patched)
    open(out_ips, 'wb').write(ips)

    md5_bin = hashlib.md5(patched).hexdigest()
    md5_ips = hashlib.md5(ips).hexdigest()
    assert md5_bin == EXPECTED_OUT_MD5 and md5_ips == EXPECTED_IPS_MD5, '产物 MD5 与定版不一致'

    print('原版 MD5 : %s' % ORIG_MD5)
    print('成品 MD5 : %s' % md5_bin)
    print('IPS  MD5 : %s' % md5_ips)
    print('改动字节 : %d / %d 区间，白名单外 0' % (len(diffs), recs))
    print('IPS 回打 : 逐字节 0 差异；关键靶子回读全部命中；长度不变')
    return 0


if __name__ == '__main__':
    sys.exit(main())
